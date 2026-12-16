"""Keep pointing speculative while an independent decoder checks each request."""

import json
from collections import deque
from concurrent.futures import Future
from statistics import median
from threading import Thread

from .local_stream import LocalStream, _subject
from .steer_consensus import (
    _COMPOUND,
    _REPAIR,
    _REQUEST,
    _mentions,
    _reading,
    _unsafe,
    _words,
    corroborate,
)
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
    # A label first agreed during a pause waits for a settled noise floor.
    _preview_rest_frames = 6

    def __init__(self, model, verifier, *, consent):
        self._verifier = verifier
        self._labels = ()
        self._job = None
        self._ring = deque(maxlen=24)
        self._speech_frames = []
        self._active_check = None
        super().__init__(model, consent=consent)

    def scene(self, scene):
        if self._closed or self._revision == scene.revision:
            return
        super().scene(scene)
        self._labels = scene.labels + scene.ambiguous * 2
        self._names = [
            (_words(label).replace(" ", ""), label) for label in self._labels
        ]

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
        self._pause_levels = deque(maxlen=14)
        self._peak = 0
        self._ambient = 0.0
        self._stable = 0
        self._last_words = ""
        self._agreed_preview = ""
        self._agreed_since = 0
        self._preview_opening = ""
        self._wait_for_rest = False
        self._preview_levels = deque(maxlen=self._preview_rest_frames)

    def _preview_label(self, text, *, finished):
        # A new preview in the very same batch as "Checking speech" cannot
        # guide the user. The completed turn gets a separate verified decision.
        if finished:
            return self._preview
        if not self._preview_opening:
            self._preview_opening = text.lstrip().partition(" ")[0]
        label, requested = _reading(text, self._names)
        agreed = ""
        other = ""
        if label and requested and not _unsafe(text, self._names):
            partial = json.loads(self._open_reader.PartialResult()).get("partial", "")
            other = " ".join(
                filter(None, [*(w["word"] for w in self._open_words), partial])
            )
            if not _unsafe(other, self._names):
                free, explicit = _reading(other, self._names)
                if free == label and explicit:
                    agreed = label
                elif _REPAIR.search(text) and _REQUEST.match(other):
                    # The unrestricted decoder can miss the original noun yet
                    # hear the request, the repair cue and its new noun exactly.
                    parts = _REPAIR.split(other)
                    if (
                        len(parts) == 2
                        and not (
                            _COMPOUND.search(parts[0])
                            and _mentions(parts[0], self._names)[0]
                        )
                        and _reading(parts[-1].strip(), self._names)[0] == label
                    ):
                        agreed = label
        # A prefix that became intelligible only after speech stopped can be
        # the first half of a cancellation. Resuming speech must not release
        # that stale label merely because enough wall time has elapsed.
        limit = max(120, 1.4 * self._ambient)
        at_rest = (
            self._quiet >= 2
            and len(self._preview_levels) >= 2
            and max(self._preview_levels[-2], self._preview_levels[-1]) <= limit
        )
        precise = bool(
            agreed and text == other and text.split()[0] == self._preview_opening
        )
        if agreed != self._agreed_preview:
            self._agreed_preview = agreed
            self._agreed_since = self._frames
            self._wait_for_rest = at_rest
        if not agreed or agreed == self._preview:
            return agreed
        age = self._frames - self._agreed_since
        if _REPAIR.search(text) and _REPAIR.search(other):
            return agreed if age >= 1 or self._quiet >= 3 else ""
        if at_rest and not precise:
            self._wait_for_rest = True
        if self._wait_for_rest:
            if (
                self._quiet < self._preview_rest_frames
                or len(self._preview_levels) < self._preview_rest_frames
            ):
                return ""
            levels = sorted(self._preview_levels)
            # Ignore isolated dips but keep a rising syllable out of the gap.
            settled = levels[-1] <= min(limit, max(2, 1.75 * levels[len(levels) // 4]))
            return agreed if settled else ""
        # Verbatim live agreement gets the fast path when the request opening
        # has survived revisions. Otherwise wait through another decoder update.
        return agreed if age >= (4 if precise else 7) else ""

    def _end_of_turn(self, rms, text, endpoint):
        ended = self._update_endpoint(rms, text, endpoint)
        if not self._quiet:
            self._pause_levels.clear()
            return False
        # A quiet first consonant can follow a pause without crossing the
        # threshold derived from the previous loud syllable. Compare it with
        # the recent pause itself. A median tolerates isolated noise dips.
        floor = (
            median(list(self._pause_levels)[-5:])
            if len(self._pause_levels) >= 5
            else None
        )
        if floor is not None and rms > max(2, 1.5 * floor):
            self._pause_levels.clear()
            self._quiet = 1
            ended = False
        self._pause_levels.append(rms)
        # Fading speech also falls below the peak-relative threshold. Require
        # the last 700 ms to have settled near the floor before closing.
        return (
            ended
            and len(self._pause_levels) == self._pause_levels.maxlen
            and max(self._pause_levels) <= max(2, 2 * floor)
        )

    def _update_endpoint(self, rms, text, endpoint):
        self._preview_levels.append(rms)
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

    def _verification_pcm(self):
        return b"".join(self._speech_frames)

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
                    self._verification_pcm(),
                    self._labels,
                ),
                daemon=True,
            ).start()
        self._speech_frames.clear()
        self._ring.clear()

    def _decision(self, first, other, words, target):
        return corroborate(first, other, words, target, self._labels)

    def poll(self):
        events = super().poll()
        if self._active_check:
            job, first, other = self._active_check
            if job.done():
                self._active_check = None
                words, target = job.result()
                if words:
                    events.append(Update("partial", words[:1024], self._revision))
                kind, name = self._decision(first, other, words, target)
                events.append(Update(kind, name, self._revision))
                events.append(Update("end", revision=self._revision))
        return events
