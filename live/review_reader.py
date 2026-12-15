"""Serialize local transcription and worker cleanup away from the Tk event loop."""

import queue
import threading
import time

from .vlm import CropWorker, crop_control


class ReviewReader:
    def __init__(self, python, model_dir, replies):
        self.python, self.model_dir = python, model_dir
        self.requests = queue.SimpleQueue()
        self.replies = replies
        self.closed = threading.Event()
        self.thread = None

    def read(self, stop, step):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="glide-review-reader")
            self.thread.start()
        self.requests.put((stop, step))

    def release(self):
        """Acknowledge after the model process has exited."""
        released = threading.Event()
        if self.thread is None or self.closed.is_set():
            released.set()
        else:
            self.requests.put(released)
        return released

    def close(self):
        if self.thread is None:
            self.closed.set()
        else:
            self.requests.put(None)

    def _run(self):
        worker = None
        try:
            while (request := self.requests.get()) is not None:
                if isinstance(request, threading.Event):
                    try:
                        if worker is not None:
                            worker.close()
                            worker = None
                    finally:
                        request.set()
                    continue
                stop, step = request
                answer = error = None
                try:
                    if not stop.is_set():
                        crop = crop_control(step.png, step.box)
                        if worker is None and not stop.is_set():
                            worker = CropWorker(self.python, self.model_dir)
                        if not stop.is_set():
                            worker.send(crop)
                            deadline = time.monotonic() + 90
                            while not stop.wait(0.025):
                                answer = worker.poll()
                                if answer is not None:
                                    break
                                if time.monotonic() >= deadline:
                                    raise TimeoutError(
                                        "The local visual read timed out."
                                    )
                except Exception as exc:  # noqa: BLE001 - report local worker failures to Tk
                    error = str(exc) or type(exc).__name__
                if worker is not None and (stop.is_set() or error is not None):
                    worker.close()
                    worker = None
                self.replies.put(("read", (stop, answer, error)))
        finally:
            try:
                if worker is not None:
                    worker.close()
            finally:
                self.closed.set()
