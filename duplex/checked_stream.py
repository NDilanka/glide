"""Keep pointing speculative while an independent decoder checks each request."""

from collections import deque
from concurrent.futures import Future
from threading import Thread

from .local_stream import LocalStream, _subject
from .steer_consensus import corroborate
from .stream_types import Update


def _decode(job, verifier, pcm, labels):
    if not job.set_running_or_notify_cancel():
        return
    try:
        job.set_result(verifier.verify(pcm, labels))
    except Exception:  # noqa: BLE001 - never surface user content from a provider
        job.set_result(("", ""))


def _ambient_level(frames):
    # The onset detector needs three voiced frames. Exclude them when
    # measuring the room, and require at least 200 ms of consistent levels.
    import numpy as np

    prior = frames[:-3]
    if len(prior) < 4:
        return 0.0
    samples = np.frombuffer(b"".join(prior), dtype="<i2").astype(np.float32)
    levels = np.sqrt(np.mean(samples.reshape(len(prior), -1) ** 2, axis=1))
    low, high = np.percentile(levels, (20, 80))
    return float(low) if high <= 1.25 * low else 0.0


class CheckedStream(LocalStream):
    """Single in-flight verification. Never block incoming speech or control."""

    _conversational_grammar = True

    def __init__(self, model, verifier, *, consent):
        self._verifier = verifier
        self._labels = ()
        self._job = None
        self._ring = deque(maxlen=24)
        self._speech_frames = []
        self._active_check = None
        super().__init__(model, consent=consent)

    def scene(self, scene):
        super().scene(scene)
        self._labels = scene.labels + scene.ambiguous * 2

    def interrupt(self):
        self._ring.clear()
        self._speech_frames.clear()
        if self._job:
            self._job.cancel()
        self._active_check = None
        super().interrupt()

    def _emit(self, kind, text=""):
        if kind == "speech":
            self._active_check = None
            self._speech_frames = list(self._ring)
            self._ambient = _ambient_level(self._speech_frames)
            self._ring.clear()
        super()._emit(kind, text)

    def audio(self, pcm):
        if self._closed or self._revision is None:
            return
        if self._speaking:
            self._speech_frames.append(pcm)
        else:
            self._ring.append(pcm)
        super().audio(pcm)

    def _reset_turn(self):
        super()._reset_turn()
        self._peak = 0
        self._ambient = 0.0
        self._stable = 0
        self._last_words = ""

    def _end_of_turn(self, rms, text, endpoint):
        # A decoder segment can end while the speaker is still talking.
        # Also accept a sustained fall relative to speech volume in a noisy room.
        self._peak = max(self._peak, rms)
        self._stable = self._stable + 1 if text == self._last_words else 0
        self._last_words = text
        threshold = max(120, min(900, self._peak * 0.15))
        # After a clear rise above the measured pre-speech floor, count a
        # sustained return to that floor even if Vosk never signals an endpoint.
        if self._peak >= 3 * self._ambient:
            threshold = max(threshold, self._ambient * 1.12)
        quiet = rms <= threshold
        self._quiet = self._quiet + 1 if quiet else 0
        incomplete = _subject(text) in ("", "the", "a", "an")
        if incomplete:
            return self._quiet >= 30 and self._stable >= 15
        return (
            self._quiet >= 16
            and self._stable >= 5
            or (bool(text) and endpoint and self._quiet >= 8 and self._stable >= 8)
        )

    def _complete(self, transcript, other, label):
        # Superseding the decision invalidates its job even if inference is
        # already in native code. Never launch concurrent calls on one model.
        self._emit("clear")
        if len(self._speech_frames) > 400 or self._job and not self._job.done():
            self._emit("end")
        else:
            self._job = Future()
            self._active_check = (self._job, transcript, other)
            self._emit("partial", "Checking speech locally…")
            Thread(
                target=_decode,
                args=(
                    self._job,
                    self._verifier,
                    b"".join(self._speech_frames),
                    self._labels,
                ),
                daemon=True,
            ).start()
        self._speech_frames.clear()
        self._ring.clear()

    def poll(self):
        events = super().poll()
        if self._active_check:
            job, first, other = self._active_check
            if job.done():
                self._active_check = None
                words, target = job.result()
                if words:
                    events.append(Update("partial", words[:1024], self._revision))
                kind, name = corroborate(first, other, words, target, self._labels)
                events.append(Update(kind, name, self._revision))
                events.append(Update("end", revision=self._revision))
        return events
