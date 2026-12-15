"""Decode one bounded, contiguous playback interruption away from Stop capture."""

import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewSuggestion:
    text: str


class FollowupWorker:
    # At 50 ms per frame this allows two seconds of decoder lag, including preroll.
    MAX_PENDING = 40

    def __init__(
        self,
        model,
        rate,
        preroll,
        deadline,
        verifier=None,
        probe=None,
        *,
        cross_check=False,
    ):
        self._pending = deque(preroll)
        self._deadline = deadline
        self._condition = threading.Condition()
        self._finished = False
        self._text = None
        self.thread = threading.Thread(
            target=self._run,
            args=(model, rate, verifier, probe, cross_check),
            name="glide-followup",
            daemon=True,
        )
        self.thread.start()

    def _finish(self, text=None):
        self._pending.clear()
        self._text = text
        self._finished = True
        self._condition.notify_all()

    def cancel(self):
        with self._condition:
            self._finish()

    def advance(self, block=None):
        """Queue a frame or poll. Never join or enter a native decoder here."""
        with self._condition:
            if time.monotonic() >= self._deadline:
                self._finish()
            elif block is not None and not self._finished:
                if len(self._pending) >= self.MAX_PENDING:
                    # Losing even one frame invalidates the whole utterance.
                    self._finish()
                else:
                    self._pending.append(block)
                    self._condition.notify()
            return self._finished, self._text

    def _run(self, model, rate, verifier, probe, cross_check):
        from .followup import Followup

        decoder = None
        text = None
        try:
            while True:
                with self._condition:
                    remaining = self._deadline - time.monotonic()
                    if self._finished or remaining <= 0:
                        return
                    if not self._pending:
                        self._condition.wait(remaining)
                        continue
                    if decoder is not None:
                        block = self._pending.popleft()
                if decoder is None:
                    decoder = Followup(
                        model, rate, verifier, probe=probe, strict_review=cross_check
                    )
                    continue  # Recheck cancellation after native construction.
                text = decoder.feed(block)
                if text or decoder.expired:
                    if not text and isinstance(decoder.suggestion, str):
                        text = ReviewSuggestion(decoder.suggestion)
                    break
        except Exception:  # noqa: BLE001 - fail just the optional question on decoder errors
            text = None
        finally:
            with self._condition:
                if not self._finished:
                    self._finish(text if time.monotonic() < self._deadline else None)
