"""Decode one bounded, contiguous playback interruption away from Stop capture."""

import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewSuggestion:
    text: str


@dataclass(frozen=True)
class _EndpointVerifier:
    """Seal one completed clip before entering a potentially slow native call."""

    worker: "FollowupWorker"
    verifier: object
    observer: object = None

    def transcribe(self, pcm, rate):
        if not self.worker.seal_input():
            return "", None
        if self.observer is not None:
            self.observer(pcm, rate)
        return self.verifier.transcribe(pcm, rate)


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
        direct_questions=False,
        question_audio=None,
    ):
        self._pending = deque(preroll)
        self._deadline = deadline
        self._condition = threading.Condition()
        self._finished = False
        self._sealed = False
        self._text = None
        self.thread = threading.Thread(
            target=self._run,
            args=(
                model,
                rate,
                verifier,
                probe,
                cross_check,
                direct_questions,
                question_audio,
            ),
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

    def seal_input(self):
        # Only the question stops taking audio. Commands are still live and
        # cancellation, the deadline and device discontinuities still apply.
        with self._condition:
            self._pending.clear()
            self._sealed = True
            return not self._finished and time.monotonic() < self._deadline

    def advance(self, block=None):
        """Queue a frame or poll. Never join or enter a native decoder here."""
        with self._condition:
            if time.monotonic() >= self._deadline:
                self._finish()
            elif block is not None and not self._finished and not self._sealed:
                if len(self._pending) >= self.MAX_PENDING:
                    # Losing even one frame invalidates the whole utterance.
                    self._finish()
                else:
                    self._pending.append(block)
                    self._condition.notify()
            return self._finished, self._text

    def _run(
        self,
        model,
        rate,
        verifier,
        probe,
        cross_check,
        direct_questions,
        question_audio,
    ):

        decoder = None
        text = None
        try:
            if direct_questions:
                from .direct_question import DirectQuestion as Decoder

                verifier = _EndpointVerifier(self, verifier, question_audio)
            else:
                from .followup import Followup as Decoder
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
                    decoder = Decoder(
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
