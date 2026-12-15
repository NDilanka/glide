"""Stream validated events for one typed request. EOF withdraws the request."""

import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from language.planner import Refuse
from service.client import TERMINAL, Client


def emit(event):
    print(json.dumps(event), flush=True)


def preview(text, planner_python, model):
    with Client(planner_python, model) as client:
        task = client.plan(text)
        finished = threading.Event()
        writer = threading.Lock()

        def withdraw():
            # A raw descriptor read avoids locking buffered stdin during Python shutdown.
            os.read(sys.stdin.fileno(), 1)
            with writer:
                if not finished.is_set():
                    try:
                        client.cancel(task)
                    except OSError:
                        pass

        threading.Thread(target=withdraw, daemon=True).start()
        try:
            while True:
                event = client.receive()
                if event["event"] == "error":
                    raise ValueError("Service refused the request")
                emit(event)
                if event["event"] in TERMINAL:
                    return
        finally:
            with writer:
                finished.set()


def main():
    if len(sys.argv) != 3:
        return 2
    try:
        frame = sys.stdin.buffer.readline(8193)
        if not frame or len(frame) > 8192 or not frame.endswith(b"\n"):
            raise ValueError("Missing, incomplete or oversized request")
        text = json.loads(frame)
        if not isinstance(text, str) or not 1 <= len(text) <= 640 or not text.isprintable():
            raise ValueError("Expected a short, single-line request")
        preview(text, *sys.argv[1:])
    except (OSError, ValueError, Refuse):
        emit({"event": "failed", "reason": "The local proposal service could not preview this request."})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
