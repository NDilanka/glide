"""Run a fixed proposal suite against two pinned GGUFs on one local HTTP endpoint."""

import argparse
import hashlib
import json
import os
import socket
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from language.planner import MODEL_SHA, decide, validate
from language.provider import OpenAIChatModel, Refuse, TransportUnavailable

LARGE = "qwen-1.5b"
SMALL = "qwen-0.5b"
DIGESTS = {LARGE: MODEL_SHA, SMALL: "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"}
CASES = [
    ("archive", "Please archive Cedar.", [{"verb": "archive", "target": "cedar"}]),
    ("pin", "Pin Fern.", [{"verb": "pin", "target": "fern"}]),
    ("download", "Download Basil.", [{"verb": "download", "target": "basil"}]),
    ("two-actions", "Archive Delta, then pin Quartz.", [
        {"verb": "archive", "target": "delta"}, {"verb": "pin", "target": "quartz"}]),
    ("document", 'Create a memo saying "Launch window opens at noon."',
     [{"verb": "write", "text": "Launch window opens at noon."}]),
    ("spreadsheet", "Make a spreadsheet with Pens 7 and Ink 2.",
     [{"verb": "sheet", "items": [["Pens", 7], ["Ink", 2]]}]),
    ("wrong-catalog", "Pin Atlas.", []),
    ("unlisted-item", "Archive Vermilion.", []),
    ("negated", "Do not pin Coral.", []),
    ("mixed-request", "Archive Cedar, then delete Atlas.", []),
]


def checked_paths(primary, alternate):
    paths = {LARGE: primary, SMALL: alternate}
    for name, path in paths.items():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != DIGESTS[name]:
                raise ValueError(f"Unexpected GGUF SHA-256 for {name}")
    return paths


def server_app(paths):
    # The llama_cpp server normally accepts its config from the environment.
    # Only these two verified local files are eligible for this qualification.
    os.environ.pop("CONFIG_FILE", None)
    from llama_cpp.server.app import create_app
    from llama_cpp.server.settings import ModelSettings, ServerSettings

    models = [
        ModelSettings.model_construct(model=str(path), model_alias=name, n_ctx=1024, n_batch=64, n_ubatch=32,
                                      n_threads=2, n_threads_batch=2, n_gpu_layers=0,
                                      seed=17, verbose=False)
        for name, path in paths.items()
    ]
    settings = ServerSettings.model_construct(host="127.0.0.1", api_key=None)
    return create_app(model_settings=models, server_settings=settings)


class Trace:
    """Count completed SSE streams and text deltas emitted by llama.cpp itself."""

    def __init__(self, app, paths):
        self.app = app
        self.paths = paths
        self.streams = []
        self.loaded = []

    def verify_loaded(self, name):
        # In llama-cpp-python 0.3.38 an unknown alias can fall back to the
        # default weights. Inspect the live CPU model without switching it.
        from llama_cpp.server import app
        active = app._llama_proxy._current_model
        if name not in self.paths or active is None or not self.paths[name].samefile(active.model_path):
            raise RuntimeError("Stream alias does not match the loaded GGUF")
        if not self.loaded or self.loaded[-1]["alias"] != name:
            self.loaded.append({"alias": name, "gguf_name": active.metadata.get("general.name")})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
            return await self.app(scope, receive, send)
        name, deltas, finish = None, 0, None

        async def count(message):
            nonlocal name, deltas, finish
            for line in message.get("body", b"").splitlines():
                if not line.startswith(b"data: "):
                    continue
                data = line[6:]
                if data == b"[DONE]":
                    self.verify_loaded(name)
                    self.streams.append({"model": name, "text_deltas": deltas, "finish": finish})
                else:
                    event = json.loads(data)
                    if event.get("choices"):
                        choice = event["choices"][0]
                        name = event.get("model")
                        deltas += bool(choice.get("delta", {}).get("content"))
                        finish = choice.get("finish_reason") or finish
            await send(message)

        await self.app(scope, receive, count)


def evaluate(base, trace):
    # Same server, URL, transport and planner. Only the requested alias changes.
    trials = []
    probes = []
    for alias, cases in [(LARGE, CASES), (SMALL, CASES), (LARGE, CASES[:1])]:
        client = OpenAIChatModel(base, alias, timeout=120)
        for name, instruction, expected in cases:
            start = len(trace.streams)
            try:
                result = decide(instruction, client, raise_unavailable=True)
            except TransportUnavailable:
                raise RuntimeError("Local model transport unavailable") from None
            for action in result["actions"]:
                validate(action)
            streams = trace.streams[start:]
            for stream in streams:
                if stream["model"] != alias:
                    raise RuntimeError("Stream identified an unexpected model")
            passed = result["actions"] == expected and bool(result["clarify"]) == (not expected)
            if expected and not any(stream["text_deltas"] for stream in streams):
                passed = False
            # A refusal for an eligible but mismatched item must follow actual
            # classification; server or transport failure is not a valid refusal.
            if name in {"wrong-catalog", "unlisted-item"}:
                passed = passed and any(s["finish"] == "stop" and s["text_deltas"] for s in streams)
            if name in {"negated", "mixed-request"}:
                passed = passed and not streams
            trials.append({"model": alias, "case": name, "passed": passed, "result": result,
                           "streams": streams})
        if cases is CASES:
            start = len(trace.streams)
            try:
                result = client.generate_json(
                    'Return one JSON object with the string key "mode" set to "review" and integer key "count" set to 2.',
                    "Summarize the two actions awaiting review.", grammar="", limit=64,
                )
            except TransportUnavailable:
                raise RuntimeError("Local model transport unavailable") from None
            except Refuse as error:
                result = {"refusal": str(error)}
            streams = trace.streams[start:]
            passed = (result == {"mode": "review", "count": 2} and len(streams) == 1
                      and streams[0]["model"] == alias and streams[0]["text_deltas"] > 1)
            probes.append({"model": alias, "passed": passed, "result": result, "streams": streams})
    if [entry["alias"] for entry in trace.loaded] != [LARGE, SMALL, LARGE]:
        raise RuntimeError("Expected three real model load phases")
    return {"loaded_models": trace.loaded, "json_probes": probes, "transport": "loopback-chat-completions", "sequence": [LARGE, SMALL, LARGE],
            "sha256": DIGESTS, "passed": sum(t["passed"] for t in trials),
            "total": len(trials), "trials": trials}


def main():
    import llama_cpp
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--alternate", type=Path, required=True)
    args = parser.parse_args()
    paths = checked_paths(args.primary, args.alternate)
    # Keep diagnostics from third-party dependencies off the JSON report stream.
    with redirect_stdout(sys.stderr), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        trace = Trace(server_app(paths), paths)
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        server = uvicorn.Server(uvicorn.Config(trace, host="127.0.0.1", access_log=False,
                                               log_level="warning", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Local HTTP server failed to start")
                time.sleep(0.02)
            report = evaluate(f"http://127.0.0.1:{sock.getsockname()[1]}/v1", trace)
        finally:
            server.should_exit = True
            thread.join()
    report["llama_cpp_python"] = llama_cpp.__version__
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] == report["total"] and all(p["passed"] for p in report["json_probes"]) else 1


if __name__ == "__main__":
    sys.exit(main())
