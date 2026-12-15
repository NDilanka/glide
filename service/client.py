"""Request local typed proposals. Print each server event as a JSON line."""

import argparse
import json
import subprocess
import sys
import threading
from pathlib import Path

from language.planner import validate
from language.provider import parse_json_reply

ROOT = Path(__file__).resolve().parents[1]
TERMINAL = {"complete", "clarify", "cancelled", "failed"}


class Client:
    """One local session. One event reader and serialized command writers."""

    def __init__(self, planner_python, model):
        self.lock = threading.Lock()
        self.child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                str(ROOT / "service" / "server.py"),
                "--planner-python",
                str(Path(planner_python).absolute()),
                "--model",
                str(Path(model).resolve()),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.sequence = 0
        self.pending = {}
        try:
            self._write({"op": "open"})
            reply = self._read()
            if reply.get("event") != "opened" or not isinstance(
                reply.get("session"), str
            ):
                raise ValueError("Session did not open")
            self.session = reply["session"]
        except BaseException:
            self.close()
            raise

    def _write(self, packet):
        self.child.stdin.write(json.dumps(packet).encode("ascii") + b"\n")
        self.child.stdin.flush()

    def _read(self):
        raw = self.child.stdout.readline(8193)
        if not raw or len(raw) > 8192 or not raw.endswith(b"\n"):
            raise ValueError("Service disconnected or sent invalid frame")
        event = parse_json_reply(raw)
        if not isinstance(event, dict):
            raise ValueError("Expected an event")  # noqa: TRY004 - malformed wire data
        return event

    def plan(self, text):
        with self.lock:
            self.sequence += 1
            seq = self.sequence
            self.pending[seq] = {"state": "sent", "actions": []}
            self._write(
                {"op": "plan", "session": self.session, "seq": seq, "text": text}
            )
            return seq

    def cancel(self, task):
        with self.lock:
            self.sequence += 1
            self._write(
                {
                    "op": "cancel",
                    "session": self.session,
                    "seq": self.sequence,
                    "task": task,
                }
            )

    def receive(self):
        packet = self._read()
        with self.lock:
            if packet.get("session") != self.session:
                raise ValueError("Unexpected service session")
            event = packet.get("event")
            if event == "error":
                self.pending.pop(packet.get("seq"), None)
                return packet
            task = packet.get("task")
            if type(task) is not int or task not in self.pending:
                raise ValueError("Unknown or retired task")
            entry = self.pending[task]
            state = entry["state"]
            actions = entry["actions"]
            if event == "queued" and state == "sent":
                entry["state"] = "queued"
            elif event == "started" and state == "queued":
                entry["state"] = "started"
            elif event == "proposal" and state == "started":
                index = packet.get("index")
                if type(index) is not int or index != len(actions) + 1 or index > 4:
                    raise ValueError("Invalid proposal order")
                action = packet.get("action")
                validate(action)
                if action in actions:
                    raise ValueError("Duplicate proposal")
                actions.append(action)
            elif event == "complete" and state == "started":
                if (
                    not actions
                    or type(packet.get("count")) is not int
                    or packet["count"] != len(actions)
                ):
                    raise ValueError("Incomplete proposal stream")
                del self.pending[task]
            elif (event == "cancelled" and state in {"queued", "started"}) or (
                event in {"failed", "clarify"} and state == "started"
            ):
                del self.pending[task]
            else:
                raise ValueError("Unexpected service event")
        return packet

    def close(self):
        if self.child.stdin is None:
            return
        try:
            self.child.stdin.close()
            # Drain remaining output while the server reaps its model workers.
            self.child.stdin = None
            self.child.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.communicate()
        finally:
            self.child.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner-python", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("text", nargs="+", help="One or more separate queued tasks")
    args = parser.parse_args()
    failed = False
    with Client(args.planner_python, args.model) as client:
        pending = {client.plan(text) for text in args.text}
        while pending:
            event = client.receive()
            print(json.dumps(event), flush=True)
            if event["event"] in TERMINAL:
                pending.discard(event["task"])
                failed |= event["event"] != "complete"
            elif event["event"] == "error":
                pending.discard(event["seq"])
                failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
