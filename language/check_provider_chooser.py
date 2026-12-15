"""Exercise the Tk provider chooser with the real planner and a synthetic SSE server."""

import json
import sys
import tempfile
import threading
import time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from panel import Panel


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def check():
    requests = []
    started, release = threading.Event(), threading.Event()
    release.set()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            require(self.path == "/v1/chat/completions", "wrong API route")
            requests.append((payload["model"], self.headers.get("Authorization")))
            started.set()
            release.wait(5)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for token in ("arch", "ive"):
                    chunk = {"choices": [{"index": 0, "delta": {"content": token}, "finish_reason": None}]}
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.write(b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server, tempfile.TemporaryDirectory() as folder:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/v1"
        args = SimpleNamespace(model=Path(folder, "local.gguf"), planner_python=sys.executable,
                               output_dir=Path(folder), warm_ocr=Path(folder), edge=False)
        root = tk.Tk()
        app = Panel(root, args)

        def open_settings():
            app.chooser_button.invoke()
            root.update()
            return app.provider_dialog

        def wait_until(test):
            deadline = time.monotonic() + 12
            while not test():
                if time.monotonic() > deadline:
                    raise TimeoutError("Panel test timed out")
                root.update()
                time.sleep(0.01)

        def planned():
            app.plan_button.invoke()
            wait_until(lambda: app.job is None)
            require(app.actions == [{"verb": "archive", "target": "atlas"}], "expected reviewed action")

        def invalidated():
            require(not app.actions and str(app.run_button["state"]) == "disabled", "stale plan retained")

        try:
            root.update()
            app.input.set("Archive Atlas.")
            require(not app.provider_args and not app.fallback_model, "expected local default")
            dialog = open_settings()
            require(dialog.mode.get() == "gguf" and not dialog.fallback.get(), "streaming enabled early")
            dialog.mode.set("stream")
            dialog.update_fields()
            for bad in ("https://example.test/v1", "http://localhost:8080/v1", "http://user@127.0.0.1/v1"):
                dialog.url.set(bad)
                dialog.apply_button.invoke()
                require(dialog.winfo_exists() and dialog.error.get(), "invalid endpoint accepted")
            dialog.url.set(url)
            dialog.alias.set("qwen-0.5b")
            dialog.apply_button.invoke()
            require(url in app.destination.get() and not requests and not app.fallback_model, "disclosure or consent failed")
            with patch.dict("os.environ", {"GLIDE_OPENAI_API_KEY": "fixture-unused"}):
                planned()
            require(requests == [("qwen-0.5b", None)], "unexpected alias, request count or authorization header")

            dialog = open_settings()
            dialog.alias.set("qwen-1.5b")
            dialog.fallback_button.invoke()
            dialog.apply_button.invoke()
            invalidated()
            require(app.fallback_model == args.model and "fallback enabled" in app.destination.get(),
                    "fallback choice missing")
            planned()

            dialog = open_settings()
            dialog.fallback_button.invoke()
            dialog.apply_button.invoke()
            invalidated()
            require(not app.fallback_model, "fallback still enabled")
            release.clear()
            started.clear()
            app.plan_button.invoke()
            wait_until(started.is_set)
            require(str(app.chooser_button["state"]) == "disabled", "planner changed during inference")
            app.stop_button.invoke()
            release.set()
            wait_until(lambda: app.job is None)
            invalidated()

            planned()
            dialog = open_settings()
            dialog.mode.set("gguf")
            dialog.update_fields()
            dialog.apply_button.invoke()
            invalidated()
            require(not app.provider_args and not app.fallback_model and "Installed GGUF" in app.destination.get(),
                    "switch to local failed")
            require(requests == [("qwen-0.5b", None)] + [("qwen-1.5b", None)] * 3, "unexpected requests")
            require(not list(Path(folder).iterdir()), "approval boundary crossed")
            return {"planner": "real subprocess", "server": "synthetic loopback SSE",
                    "verified_aliases": ["qwen-0.5b", "qwen-1.5b"], "http_requests": len(requests),
                    "stale_plan_discarded": True, "stop_discarded_late_result": True,
                    "credential_header_absent": True, "artifacts_created": 0}
        finally:
            release.set()
            app.close()
            if app.job is not None:
                root.mainloop()
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
