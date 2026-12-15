"""Continuous local observation while a separate CPU process deliberates."""

import hashlib
import json
import queue
import subprocess
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SURFACE = (HERE / "surface.js").read_text(encoding="utf8")


class Model:
    def __init__(self, python, model=None, *, provider_args=None):
        self.child = subprocess.Popen(
            [
                str(python),
                "-I",
                str(HERE / "decide.py"),
                *(provider_args or ["--model", str(model)]),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.inbox = queue.Queue(maxsize=1)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.child.stdout:
            self.inbox.put(line)

    def send(self, request):
        self.child.stdin.write(json.dumps(request).encode("ascii") + b"\n")
        self.child.stdin.flush()

    def poll(self):
        try:
            raw = self.inbox.get_nowait()
        except queue.Empty:
            if self.child.poll() is not None:
                raise RuntimeError("Planner exited")
            return None
        result = json.loads(raw)
        if not isinstance(result, str):
            raise TypeError("Planner could not select an action")
        return result

    def close(self):
        self.child.stdin.close()
        try:
            self.child.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.reader.join(timeout=1)
        self.child.stdout.close()


class Stream:
    def __init__(self, page, stop, vision=None, on_change=None):
        self.on_change = on_change
        self.vision = vision
        self.verified = 0
        self.page, self.stop = page, stop
        self.frames = self.changes = self.discards = self.overlap = 0
        self.last = None
        self.generation = 0

    def guard(self):
        if self.stop.is_set():
            raise InterruptedError("Stopped by user")

    def capture(self):
        self.guard()
        state = self.page.evaluate(SURFACE)
        pixels = self.page.screenshot(type="png", timeout=3000)
        current = (state, hashlib.sha256(pixels).digest())
        self.guard()
        if current != self.last:
            if self.last is not None:
                self.changes += 1
            self.generation += 1
            self.last = current
            self.png = pixels
            if self.on_change:
                self.on_change(pixels)
        self.frames += 1
        return state

    def predict(self, model, request, after_send=None):
        version = self.generation
        model.send(request)
        if after_send:
            after_send()
        deadline = time.monotonic() + 90
        while True:
            self.guard()
            reply = model.poll()
            if reply is not None:
                self.capture()
                if version != self.generation:
                    self.discards += 1
                    return None
                return reply
            if time.monotonic() > deadline:
                raise TimeoutError("Planner deadline exceeded")
            self.capture()
            self.overlap += 1
            self.page.wait_for_timeout(65)

    def commit(self, state, index, value):
        version = self.generation
        self.capture()
        self.guard()
        control = state["controls"][index]
        if (
            version == self.generation
            and self.vision is not None
            and control.get("kind") != "scroll"
        ):
            if not self.vision.verify(self.png, control):
                raise RuntimeError("Pixels do not confirm the requested control")
            self.verified += 1
            self.capture()
            self.guard()
        if version == self.generation and self.page.evaluate(
            SURFACE, {"state": state, "index": index, "value": value}
        ):
            return True
        self.discards += 1
        return False
