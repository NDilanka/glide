"""Overlap local verification with a pause in a single reviewed voice command."""

import re
from collections import deque
from concurrent.futures import Future
from threading import Thread

from .checked_stream import CheckedStream, _decode
from .steer_consensus import _REPAIR, _reading, _unsafe, _words, decide

_REPEATED = re.compile(r"\b(actually|sorry) \1\b")


def _joined(frames):
    """Shorten internal digital silence, preserving both speech boundaries."""
    out = []
    zeros = 0
    for frame in frames:
        if not any(frame):
            zeros += 1
            continue
        out.extend([bytes(2400)] * (min(zeros, 5) if out else zeros))
        zeros = 0
        out.append(frame)
    out.extend([bytes(2400)] * zeros)
    return b"".join(out)


class ReviewStream(CheckedStream):
    """Keep both streaming readers live across short hesitation and correction.

    Start a private, disposable verification during near silence. A pause
    alone never publishes a result. Only the complete turn goes through the
    usual checks, and the application still requires a separate approval.
    """

    # One frame is 50 ms. The quiet guard is longer than the 800 ms endpoint
    # used by the general streaming panel. The review is limited to one turn.
    _GUARD = 23
    _LEAD = 6

    def __init__(self, model, verifier, *, consent):
        self._deferred_pcm = None
        super().__init__(model, verifier, consent=consent)

    def interrupt(self):
        self._deferred_pcm = None
        super().interrupt()

    def _emit(self, kind, text=""):
        if kind == "speech":
            self._deferred_pcm = None
        super()._emit(kind, text)

    def _reset_turn(self):
        super()._reset_turn()
        self._scratch = None
        self._superseded = None
        self._silent = 0
        self._pause = 0
        self._floor = None
        self._low_tail = deque(maxlen=2 * self._GUARD)

    def _recurring_noise(self, rms):
        # Compare two full guard intervals. Release only on the lower half of
        # the earlier noise levels and after the newer peaks fit that envelope.
        if len(self._low_tail) < self._low_tail.maxlen or self._stable < len(
            self._low_tail
        ):
            return False
        levels = list(self._low_tail)
        earlier = sorted(levels[: self._GUARD])
        recent_peak = max(levels[self._GUARD :])
        return (
            earlier[-1] > 2
            and 2 < recent_peak <= 1.25 * earlier[-1]
            and rms <= max(2, earlier[self._GUARD // 2])
        )

    def _end_of_turn(self, rms, text, endpoint):
        ended = self._update_endpoint(rms, text, endpoint)
        if self._quiet and rms <= 120:
            self._low_tail.append(rms)
        else:
            self._low_tail.clear()
        # Relative silence can include a soft syllable after a loud word.
        # A clear rise above the local pause floor restarts the guard.
        if not self._quiet or (
            self._floor is not None and rms > max(2, 2 * self._floor)
        ):
            self._pause = 0
            self._floor = None
        if self._quiet:
            self._pause += 1
            self._floor = rms if self._floor is None else min(rms, self._floor)
        # Only reuse early work over a near-silent suffix. A room with
        # sustained background noise always gets the ordinary full decode.
        if self._quiet and rms <= 2:
            self._silent += 1
        else:
            self._silent = 0
            if self._scratch is not None:
                self._superseded = self._scratch
                self._scratch = None
        guarded = self._pause >= self._GUARD and (
            not self._silent or self._silent >= 21
        )
        if ended and not guarded and self._recurring_noise(rms):
            # Intermittent noise can repeatedly reset both silence counters.
            # Check the complete audio instead of relying on a quiet prefix.
            if self._scratch is not None:
                self._superseded = self._scratch
                self._scratch = None
            return True
        if (
            self._silent >= self._LEAD
            and text
            and self._scratch is None
            and (self._job is None or self._job.done())
            and len(self._speech_frames) <= 400
        ):
            self._job = Future()
            self._scratch = self._job
            self._start_decode(_joined(self._speech_frames))
        # A fading syllable can count as several quiet packets before a
        # true silent gap begins. Require a full second of *complete*
        # near-silent packets, plus one for the unknown frame alignment.
        return ended and guarded

    def _start_decode(self, pcm):
        Thread(
            target=_decode,
            args=(self._job, self._verifier, pcm, self._labels),
            daemon=True,
        ).start()

    def _complete(self, transcript, other, label):
        check = self._scratch
        # A slow pass over a discarded prefix can still own the model when
        # the correction ends. Keep only the complete, locally grounded turn.
        # New speech and interruption immediately discard this one-slot wait.
        if (
            check is None
            and self._superseded is not None
            and self._superseded is self._job
            and not self._job.done()
            and len(self._speech_frames) <= 400
            # The simple provider can miss a conversational repair. Let
            # both live readings justify waiting, never a final selection.
            and (label or decide(transcript, other, "", self._labels))
        ):
            check = Future()
            self._deferred_pcm = _joined(self._speech_frames)
        if check is None or len(self._speech_frames) > 400:
            super()._complete(transcript, other, label)
            return
        self._emit("clear")
        self._active_check = (check, transcript, other)
        self._emit("partial", "Checking speech locally…")
        self._speech_frames.clear()
        self._ring.clear()
        self._scratch = None

    def _decision(self, first, other, words, target):
        result = super()._decision(first, other, words, target)
        if result[0] != "clear" or max(map(len, (first, other, words))) > 2048:
            return result
        # A shared streaming model can repeat a repair cue in both reads.
        # Only the one-shot UI with separate approval may reconcile it.
        # Never alter the original readings, any label or a negative word.
        scene, free, independent = map(_words, (first, other, words))
        match = _REPEATED.search(scene)
        if not match or _REPEATED.findall(free) != [match[1]]:
            return result
        if any(match[1] in _words(label).split() for label in self._labels):
            return result
        clean = _REPEATED.sub(r"\1", scene, count=1)
        if (
            clean != independent
            or len(_REPAIR.split(clean)) != 2
            or scene.split()[1:] != free.split()[1:]
            or not free.split()[0].isalpha()
            or free.split()[0] in {"ignore", "skip", "avoid", "dismiss", "forget"}
        ):
            return result
        names = [(_words(label).replace(" ", ""), label) for label in self._labels]
        if _unsafe(other, names) or not _reading(first, names)[0]:
            return result
        return super()._decision(clean, _REPEATED.sub(r"\1", free), words, target)

    def poll(self):
        if self._deferred_pcm is not None and self._job.done():
            self._job = self._active_check[0]
            pcm, self._deferred_pcm = self._deferred_pcm, None
            self._start_decode(pcm)
        return super().poll()
