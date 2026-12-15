"""Consume one-shot macOS fixture frames and answer a local color question."""

import argparse
import base64
import io
import json
import math
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

MAX_LINE = 1_400_000
MAX_AGE = 5.0


@dataclass(frozen=True)
class WindowFrame:
    # ScreenCaptureKit global points, then tightly packed, top-first sRGB pixels.
    origin: tuple
    width: int
    height: int
    source_scale: float
    rgb: bytes

    def color(self):
        # The test swatch occupies the central region, far from text or chrome.
        x, y = self.width // 2, self.height // 2
        counts = {"blue": 0, "orange": 0}
        for row in range(y - 4, y + 5):
            for col in range(x - 4, x + 5):
                pos = (row * self.width + col) * 3
                r, g, b = self.rgb[pos:pos + 3]
                if b > r + 70 and b > g + 50:
                    counts["blue"] += 1
                if r > b + 100 and r > g + 60:
                    counts["orange"] += 1
        return next((name for name, votes in counts.items() if votes >= 75), "uncertain")


def geometry(raw):
    if (not isinstance(raw, list) or len(raw) != 5
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in raw)):
        raise ValueError("Invalid geometry")
    x, y, width, height, scale = raw
    if width != 480 or height != int(height) or not 300 <= height <= 400 or not 0.5 <= scale <= 4:
        raise ValueError("Unsupported geometry")
    return x, y, int(width), int(height), scale


class Session:
    def __init__(self, nonce, pid, clock=time.monotonic):
        self.nonce, self.pid, self.clock = nonce, pid, clock
        self.window = None
        self.paused = False
        self.latest = 0
        self.pending = None

    def receive(self, msg):
        try:
            return self.apply(msg)
        except (ValueError, KeyError, TypeError, OSError, OverflowError):
            self.pending = None
            self.paused = True
            raise ValueError("Frame refused") from None

    def apply(self, msg):
        target = msg["target"]
        if (not isinstance(target, dict) or target.get("nonce") != self.nonce
            or type(target.get("pid")) is not int or target["pid"] != self.pid
            or type(target.get("window")) is not int or not 0 < target["window"] < 2**32):
            raise ValueError
        op = msg["op"]
        if op == "bind" and self.window is None:
            self.window = target["window"]
            return
        if target["window"] != self.window:
            raise ValueError
        if op == "stop":
            self.paused, self.pending = True, None
            return
        if op == "resume" and self.paused:
            self.paused, self.pending = False, None
            return
        if (self.paused or type(msg.get("id")) is not int
            or msg.get("permitted") is not True or msg.get("visible") is not True):
            raise ValueError
        shape = geometry(msg["geometry"])
        stamp = msg.get("started_ns")
        if type(stamp) is not int or not 0 < stamp < 2**63:
            raise ValueError
        when = stamp / 1_000_000_000
        if not 0 <= self.clock() - when < MAX_AGE:
            raise ValueError
        if op == "begin" and self.pending is None and msg["id"] > self.latest:
            self.latest = msg["id"]
            self.pending = (stamp, shape)
            return
        if op != "frame" or not self.pending or msg["id"] != self.latest:
            raise ValueError
        original_stamp, before = self.pending
        self.pending = None
        if stamp != original_stamp or before != shape:
            raise ValueError
        encoded = msg["png"]
        if not isinstance(encoded, str) or len(encoded) > 1_333_336:
            raise ValueError
        png = base64.b64decode(encoded, validate=True)
        x, y, width, height, scale = shape
        with Image.open(io.BytesIO(png), formats=["PNG"]) as image:
            if image.size != (width, height) or getattr(image, "n_frames", 1) != 1:
                raise ValueError
            rgb = image.convert("RGB").tobytes()
        if self.clock() - when >= MAX_AGE:
            raise ValueError
        return WindowFrame((x, y), width, height, scale, rgb)


def read(binary):
    nonce = str(uuid.uuid4())
    with subprocess.Popen([str(binary.resolve()), "--fixture", nonce], stdout=subprocess.PIPE,
                          stdin=subprocess.DEVNULL) as child:
        session = Session(nonce, child.pid)
        try:
            while raw := child.stdout.readline(MAX_LINE + 1):
                if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                    raise ValueError("Invalid capture message")
                frame = session.receive(json.loads(raw))
                if frame is not None:
                    print(json.dumps({"question": "What color is the status swatch?",
                                      "answer": frame.color(), "width": frame.width,
                                      "height": frame.height}), flush=True)
                    del frame
                del raw
            if child.wait(timeout=3) != 0 or session.window is None:
                raise ValueError("Capture fixture ended without a valid session")
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--native", type=Path, required=True, help="Compiled local GlideWindowCapture executable")
    args = cli.parse_args()
    if sys.platform != "darwin":
        cli.error("The native reader needs macOS 14.2+. Run test_protocol.py for the Linux simulation.")
    try:
        read(args.native)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        cli.exit(1, "Capture session ended without a valid frame or fixture.\n")
