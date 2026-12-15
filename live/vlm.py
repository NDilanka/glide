"""Review a VLM-transcribed control in the disposable live lab."""

import argparse
import base64
import hashlib
import io
import json
import math
import queue
import subprocess
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from .agent import _COPIES, open_app
from .preview import APPS
from .stream import Stream

WORKER = Path(__file__).resolve().parents[1] / "vlm" / "worker.py"
MAX_CROP_BYTES = 256 * 1024
MAX_REPLY_BYTES = 4096


class CropWorker:
    """Exchange one bounded crop at a time with the local worker process."""

    def __init__(self, python, model):
        self.requests = queue.Queue(maxsize=1)
        self.replies = queue.Queue(maxsize=1)
        self.pending = self.closed = False
        # This worker has one immutable model and one fixed transcription prompt.
        # Retain only the last digest and answer, never a crop or approval.
        self._last = self._pending_digest = None
        self.last_cached = False
        self.child = subprocess.Popen(
            [str(python), "-I", str(WORKER), "--model-dir", str(model)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.io = threading.Thread(target=self._exchange, daemon=True)
        self.io.start()

    def send(self, png):
        if self.pending or self.closed:
            raise RuntimeError("VLM worker already has a pending crop or is closed")
        if not isinstance(png, bytes) or not 0 < len(png) <= MAX_CROP_BYTES:
            raise ValueError("Expected a bounded PNG crop")
        self.pending = True
        self._pending_digest = hashlib.sha256(png).digest()
        self.last_cached = (
            self._last is not None and self._last[0] == self._pending_digest
        )
        if self.last_cached:
            self.replies.put_nowait(self._last[1])
        else:
            self.requests.put_nowait(png)

    def _exchange(self):
        try:
            while not self.closed and (png := self.requests.get()) is not None:
                request = {"image": base64.b64encode(png).decode("ascii")}
                self.child.stdin.write(json.dumps(request).encode("ascii") + b"\n")
                self.child.stdin.flush()
                line = self.child.stdout.readline(MAX_REPLY_BYTES + 1)
                if not line.endswith(b"\n") or len(line) > MAX_REPLY_BYTES:
                    raise RuntimeError("VLM worker exited or sent an oversized reply")
                reply = json.loads(line)
                if not (isinstance(reply, dict) and isinstance(reply.get("text"), str)):
                    raise TypeError("VLM worker did not return a transcription")
                self.replies.put_nowait(reply["text"])
        except (OSError, ValueError, RuntimeError, TypeError) as exc:
            self.replies.put_nowait(exc)
        finally:
            try:
                self.child.stdin.close()
            except BrokenPipeError:
                pass

    def poll(self):
        try:
            reply = self.replies.get_nowait()
        except queue.Empty:
            return None
        self.pending = False
        if isinstance(reply, Exception):
            self.close()
            raise RuntimeError("Local VLM request failed") from reply  # noqa: TRY004 - wrap worker failures
        if not self.closed and reply:
            self._last = (self._pending_digest, reply)
        self._pending_digest = None
        return reply

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._last = self._pending_digest = None
        try:
            self.requests.put_nowait(None)
        except queue.Full:
            pass  # The in-flight exchange will exit when its process closes.
        if self.pending and self.child.poll() is None:
            self.child.terminate()
        try:
            self.child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.io.join(timeout=1)
        self.child.stdout.close()


def crop_control(png, box):
    x, y, width, height = box
    left, top = math.ceil(x), math.ceil(y)
    right, bottom = math.floor(x + width), math.floor(y + height)
    with Image.open(io.BytesIO(png), formats=("PNG",)) as image:
        if not (
            0 <= left < right <= image.width
            and 0 <= top < bottom <= image.height
            and 8 <= right - left <= 320
            and 8 <= bottom - top <= 120
        ):
            raise ValueError("The selected control needs a small, fully visible crop")
        crop = image.crop((left, top, right, bottom)).convert("RGB")
        with io.BytesIO() as output:
            crop.save(output, format="PNG")
            return output.getvalue()


@dataclass(frozen=True)
class Result:
    outcome: str
    transcription: str | None
    inference_ms: int


def inspect(stream, worker, label, review, *, after_send=None):
    """Transcribe the requested control and dispatch only after current review."""
    if stream.page not in _COPIES:
        raise ValueError("Use a disposable live lab page")
    if not label.isalpha() or len(label) > 64:
        raise ValueError("Enter one concrete control label")
    state = stream.capture()
    matches = [
        (index, control)
        for index, control in enumerate(state["controls"])
        if control["kind"] == "click"
        and control["label"].casefold() == label.casefold()
    ]
    if len(matches) != 1 or not matches[0][1]["text"]:
        raise ValueError("Choose a unique visible text button")
    index, control = matches[0]
    crop = crop_control(stream.png, control["box"])
    started = time.perf_counter()
    answer = stream.predict(worker, crop, after_send)
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    if answer is None:
        return Result("stale inference", None, elapsed_ms)
    if answer.casefold() != label.casefold():
        return Result("label mismatch", answer, elapsed_ms)
    verified_version = stream.generation
    stream.guard()
    approved = review(label, answer, crop)
    stream.guard()
    if approved is not True:
        return Result("review declined", answer, elapsed_ms)
    stream.capture()
    if stream.generation != verified_version:
        stream.discards += 1
        return Result("stale review", answer, elapsed_ms)
    if not stream.commit(state, index, ""):
        return Result("stale review", answer, elapsed_ms)
    return Result("delivered", answer, elapsed_ms)


def worker_arguments(parser):
    parser.add_argument("--edge", action="store_true", help="Use installed Edge")
    parser.add_argument("--vlm-python", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    worker_arguments(parser)
    parser.add_argument(
        "--label", choices=("Equipment", "Staff", "Itinerary"), default="Staff"
    )
    args = parser.parse_args()

    def review(label, answer, _crop):
        print(f"The pixels read {answer!r}. Inspect the button in the lab window.")
        return input(f"Type {label} to click it once: ") == label

    with (
        sync_playwright() as pw,
        closing(
            pw.chromium.launch(
                headless=False,
                channel="msedge" if args.edge else None,
                args=["--disable-gpu"],
            )
        ) as browser,
        closing(CropWorker(args.vlm_python, args.model_dir)) as worker,
    ):
        page = open_app(browser, APPS["Directory"])
        print(f"Reading the {args.label!r} control on the local CPU…", flush=True)
        result = inspect(Stream(page, threading.Event()), worker, args.label, review)
        print(f"{result.outcome} ({result.inference_ms} ms)")
        if result.outcome == "delivered":
            input("Press Enter to close the disposable app. ")


if __name__ == "__main__":
    main()
