"""Smoke-test real streamed chat over a temporary loopback-only HTTP server."""

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if __package__:
    from .planner import LocalModel, OpenAIChatModel, decide
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from planner import LocalModel, OpenAIChatModel, decide


_MODEL_ID = "glide-loopback-smoke"
_PLAN = {"actions": [{"verb": "archive", "target": "atlas"}], "clarify": None}
_STEP = {"step": "archive"}


def _exercise(model):
    plan = decide("Archive Atlas.", model)
    if plan != _PLAN:
        raise RuntimeError(f"Unexpected planning result {plan!r}")
    step = model.generate_json(
        'Return one JSON object with the key "step" and the value "archive".',
        "Observation: The enabled button says Archive. Choose that step.",
        grammar='root ::= "{\\"step\\":\\"archive\\"}"',
        limit=64,
    )
    if step != _STEP:
        raise RuntimeError(f"Unexpected JSON result {step!r}")
    return {"plan": plan, "json": step}


def smoke(model_path):
    local = LocalModel(model_path)
    local_result = _exercise(local)
    streamed_chunks = []

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(90)
            super().setup()

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 49_152:
                    raise ValueError
                payload = json.loads(self.rfile.read(length))
                if (
                    payload.get("model") != _MODEL_ID
                    or payload.get("stream") is not True
                    or type(payload.get("max_tokens")) is not int
                    or not 1 <= payload["max_tokens"] <= 64
                    or [message["role"] for message in payload["messages"]]
                    != ["system", "user"]
                ):
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError):
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                chunks = local.llm.create_chat_completion(
                    payload["messages"],
                    model=_MODEL_ID,
                    temperature=0,
                    max_tokens=payload["max_tokens"],
                    response_format=payload.get("response_format"),
                    stream=True,
                )
                count = 0
                for chunk in chunks:
                    self.wfile.write(b"data: " + json.dumps(chunk).encode("ascii") + b"\n\n")
                    self.wfile.flush()
                    count += 1
                streamed_chunks.append(count)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except OSError:
                pass

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}/v1"
            http_result = _exercise(OpenAIChatModel(base_url, _MODEL_ID, timeout=90))
        finally:
            server.shutdown()
            thread.join()
    if len(streamed_chunks) != 2 or min(streamed_chunks) < 2:
        raise RuntimeError("Expected two completed multi-chunk streams")
    return {"local": local_result, "loopback_http": http_result, "streamed_chunks": streamed_chunks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(smoke(args.model)))


if __name__ == "__main__":
    main()
