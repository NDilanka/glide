"""Single-tool MCP server over newline-delimited JSON-RPC on local stdio."""

import argparse
import json
import sys
import threading
from pathlib import Path

# Allow MCP clients to launch this absolute script in an isolated interpreter,
# independently of the client's current directory.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from language.provider import Refuse, parse_json_reply
from sdk.review import ReviewPlanner

VERSION = "2025-06-18"
TOOL = {
    "name": "glide_propose_plan",
    "description": "Propose validated Glide actions for local human review.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "instruction": {"type": "string", "minLength": 1, "maxLength": 640}
        },
        "required": ["instruction"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}
MAX_LINE = 16_384


def valid_id(value):
    return type(value) in (int, str)


class Server:
    """The reader remains available for Stop while the one inference worker runs."""

    def __init__(self, planner, write):
        self.planner = planner
        self.write = write
        self.lock = threading.Lock()
        self.stage = "new"
        self.active = None
        self.stop = threading.Event()
        self.worker = None

    def reply(self, rid, **payload):
        # The caller holds the lock across both cancellation checks and output.
        self.write({"jsonrpc": "2.0", "id": rid, **payload})

    def error(self, rid, code, message):
        self.reply(rid, error={"code": code, "message": message})

    def receive(self, raw):
        with self.lock:
            try:
                request = parse_json_reply(raw)
            except Refuse:
                self.error(None, -32700, "Parse error")
                return
            if (
                not isinstance(request, dict)
                or request.get("jsonrpc") != "2.0"
                or not isinstance(request.get("method"), str)
                or "id" in request
                and not valid_id(request["id"])
            ):
                self.error(None, -32600, "Invalid request")
                return
            method = request["method"]
            params = request.get("params", {})
            if "id" not in request:
                if isinstance(params, dict):
                    self.notify(method, params)
                return
            rid = request["id"]
            if rid == self.active:
                self.error(None, -32600, "Duplicate outstanding request ID")
                return
            if not isinstance(params, dict) or not isinstance(
                params.get("_meta", {}), dict
            ):
                self.error(rid, -32602, "Invalid params")
                return
            params.pop("_meta", None)
            if method == "initialize":
                if (
                    self.stage != "new"
                    or not isinstance(params.get("protocolVersion"), str)
                    or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(params.get("clientInfo"), dict)
                    or not all(
                        isinstance(params["clientInfo"].get(k), str)
                        for k in ("name", "version")
                    )
                ):
                    self.error(rid, -32602, "Invalid initialization")
                    return
                self.stage = "initializing"
                self.reply(
                    rid,
                    result={
                        "protocolVersion": VERSION,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "glide-review", "version": "0.1"},
                    },
                )
            elif method == "ping" and not params:
                self.reply(rid, result={})
            elif self.stage != "ready":
                self.error(rid, -32002, "Initialize the session first")
            elif method == "tools/list" and not params:
                self.reply(rid, result={"tools": [TOOL]})
            elif method == "tools/call":
                self.call(rid, params)
            elif method in ("tools/list", "ping"):
                self.error(rid, -32602, "Invalid params")
            else:
                self.error(rid, -32601, "Method not found")

    def notify(self, method, params):
        if method == "notifications/initialized" and self.stage == "initializing":
            self.stage = "ready"
        if (
            method == "notifications/cancelled"
            and valid_id(params.get("requestId"))
            and params["requestId"] == self.active
        ):
            self.stop.set()

    def call(self, rid, params):
        args = params.get("arguments")
        if (
            set(params) != {"name", "arguments"}
            or params["name"] != TOOL["name"]
            or not isinstance(args, dict)
            or set(args) != {"instruction"}
            or not isinstance(args["instruction"], str)
            or not args["instruction"].isprintable()
            or not 1 <= len(args["instruction"]) <= 640
            or not args["instruction"].strip()
        ):
            self.error(
                rid,
                -32602,
                "Expected glide_propose_plan with one printable instruction",
            )
            return
        if self.active is not None:
            self.error(rid, -32000, "A planning request is active")
            return
        self.active = rid
        self.stop = threading.Event()
        self.worker = threading.Thread(
            target=self.plan, args=(rid, args["instruction"])
        )
        self.worker.start()

    def plan(self, rid, instruction):
        try:
            proposal = self.planner.propose(instruction, stop=self.stop)
            result = {
                "content": [
                    {"type": "text", "text": json.dumps(proposal, ensure_ascii=True)}
                ]
            }
        except Refuse:
            result = {
                "isError": True,
                "content": [
                    {"type": "text", "text": "Instruction or proposal refused."}
                ],
            }
        except Exception:  # noqa: BLE001 - keep model errors out of the protocol
            result = {
                "isError": True,
                "content": [{"type": "text", "text": "Local planner unavailable."}],
            }
        with self.lock:
            try:
                if not self.stop.is_set():
                    self.reply(rid, result=result)
            finally:
                self.active = None

    def close(self):
        with self.lock:
            self.stop.set()
        if self.worker is not None:
            self.worker.join()


def serve(planner, incoming, outgoing):
    def write(message):
        outgoing.write((json.dumps(message, ensure_ascii=True) + "\n").encode("ascii"))
        outgoing.flush()

    server = Server(planner, write)
    try:
        while line := incoming.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = incoming.readline(MAX_LINE + 1)
                with server.lock:
                    server.error(None, -32600, "Request exceeds size limit")
            else:
                try:
                    line = line.decode("utf-8", "strict")
                except UnicodeDecodeError:
                    line = ""
                server.receive(line)
    finally:
        server.close()


def main():
    parser = argparse.ArgumentParser(
        description="Serve Glide review over local MCP stdio."
    )
    parser.add_argument("--model", help="Load the reviewed GGUF from this local file")
    args = parser.parse_args()
    try:
        planner = ReviewPlanner(args.model)
    except (ValueError, OSError, ImportError):
        parser.exit(1, "Could not load the configured local model.\n")
    try:
        serve(planner, sys.stdin.buffer, sys.stdout.buffer)
    except (KeyboardInterrupt, BrokenPipeError):
        pass


if __name__ == "__main__":
    main()
