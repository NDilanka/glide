"""One private, short-lived GGUF worker per review window."""

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path


class LocalSession:
    """Only one caller. A cancellation always retires the worker and its pipes."""

    def __init__(self, python, model, *, idle_seconds=60, timeout=120):
        self.command = [
            str(Path(python).absolute()),
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            str(Path(model).resolve()),
        ]
        self.idle_seconds = idle_seconds
        self.timeout = timeout
        self._lock = threading.Lock()
        self._child = self._timer = None
        self._busy = self._closed = False

    def _start(self):
        env = os.environ.copy()
        env.pop("GLIDE_OPENAI_API_KEY", None)
        return subprocess.Popen(
            self.command,
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    @staticmethod
    def _dispose(child):
        if child is None:
            return
        if child.poll() is None:
            child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()

    def _expire(self):
        with self._lock:
            if self._timer is not threading.current_thread():
                return
            child, self._child, self._timer = self._child, None, None
        self._dispose(child)

    def close(self):
        """Revoke immediately. An in-flight request will dispose its own child."""
        with self._lock:
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._busy:
                return
            child, self._child = self._child, None
        if child is not None:
            threading.Thread(target=self._dispose, args=(child,)).start()

    def _schedule_expiry(self):
        self._timer = threading.Timer(self.idle_seconds, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def prepare(self):
        """Start loading weights without transmitting a draft or granting a job."""
        with self._lock:
            if self._closed or self._busy or self._child is not None:
                return False
            self._child = self._start()
            self._schedule_expiry()
            return True

    def request(self, text, stop, *, on_text=None):
        if not isinstance(text, str) or len(text) > 640:
            raise ValueError("Provide an instruction of up to 640 characters.")
        with self._lock:
            if stop.is_set() or self._closed:
                raise InterruptedError("Stopped")
            if self._busy:
                raise RuntimeError("A plan is already in progress.")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._child is None or self._child.poll() is not None:
                self._dispose(self._child)
                self._child = self._start()
            child = self._child
            self._busy = True

        token = uuid.uuid4().hex
        replies = queue.Queue(maxsize=1)

        def exchange():
            try:
                payload = text if on_text is None else {"ask": text}
                request = json.dumps([token, payload]).encode("ascii") + b"\n"
                child.stdin.write(request)
                child.stdin.flush()
                answer = ""
                for _ in range(194):
                    line = child.stdout.readline(80001)
                    if len(line) > 80000 or not line.endswith(b"\n"):
                        raise ValueError("Invalid planner response size")
                    packet = json.loads(line)
                    if (
                        not isinstance(packet, list)
                        or len(packet) != 2
                        or packet[0] != token
                    ):
                        raise ValueError("Unexpected planner response")
                    data = packet[1]
                    if on_text is None:
                        replies.put(data)
                        return
                    if data is None and answer.strip():
                        replies.put(answer.strip())
                        return
                    if not isinstance(data, str) or len(answer) + len(data) > 4096:
                        raise ValueError("Invalid local text reply")
                    answer += data
                    if not stop.is_set() and not self._closed:
                        on_text(answer)
                raise ValueError("Reply did not terminate")
            except Exception as exc:  # noqa: BLE001 - relay decoder and UI callback failures
                replies.put(exc)

        reusable = False
        try:
            threading.Thread(target=exchange, daemon=True).start()
            deadline = time.monotonic() + self.timeout
            while True:
                if self._closed or stop.is_set():
                    raise InterruptedError("Stopped")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Local planning timed out")
                try:
                    result = replies.get(timeout=0.025)
                except queue.Empty:
                    continue
                if self._closed or stop.is_set():
                    raise InterruptedError("Stopped")
                if isinstance(result, Exception):
                    raise RuntimeError(  # noqa: TRY004 - translate worker errors
                        "Local planner returned an invalid response"
                    ) from result
                from runtime_host import checked_proposal

                proposal = checked_proposal(result) if on_text is None else result
                reusable = True
                return proposal
        finally:
            with self._lock:
                self._busy = False
                keep = reusable and not stop.is_set() and not self._closed
                if keep:
                    self._schedule_expiry()
                else:
                    self._child = None
            if not keep:
                self._dispose(child)


def answer_stream(model, text):
    """Text channel only. Its output never reaches the action parser."""
    system = (
        "You are a local writing and question-answering assistant. You cannot see "
        "the screen, take actions, or access files. Answer only the request in "
        "at most 60 words. For drafting requests return just the draft."
    )
    request = text.replace("<|", "\\u003c|")
    prompt = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{request}<|im_end|>\n<|im_start|>assistant\n"
    for packet in model.llm(
        prompt, temperature=0, stream=True, max_tokens=192, stop=["<|im_end|>"]
    ):
        choice = packet["choices"][0]
        if choice["finish_reason"] == "length":
            raise ValueError("Incomplete local reply")
        if choice["text"]:
            yield choice["text"]


def worker():
    # Loaded in an isolated planner interpreter, without the action host.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from planner import LocalModel, decide

    model = LocalModel(Path(sys.argv[1]))
    for line in sys.stdin.buffer:
        token, text = json.loads(line)
        if isinstance(text, dict) and set(text) == {"ask"}:
            for chunk in answer_stream(model, text["ask"]):
                print(json.dumps([token, chunk]), flush=True)
            print(json.dumps([token, None]), flush=True)
            continue
        # Reuse weights and prompt-prefix computation. Every plan starts with
        # a complete one-shot prompt and no conversation history.
        answer = decide(text, model)
        print(json.dumps([token, answer]), flush=True)


if __name__ == "__main__":
    worker()
