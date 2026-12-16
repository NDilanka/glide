"""Overlap local verification with a pause in a single reviewed voice command."""

from concurrent.futures import Future
from threading import Thread

from .checked_stream import CheckedStream, _decode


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

    def _reset_turn(self):
        super()._reset_turn()
        self._scratch = None
        self._silent = 0
        self._pause = 0
        self._floor = None

    def _end_of_turn(self, rms, text, endpoint):
        ended = super()._end_of_turn(rms, text, endpoint)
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
            self._scratch = None
        if (
            self._silent >= self._LEAD
            and text
            and self._scratch is None
            and (self._job is None or self._job.done())
            and len(self._speech_frames) <= 400
        ):
            self._job = Future()
            self._scratch = self._job
            Thread(
                target=_decode,
                args=(
                    self._job,
                    self._verifier,
                    _joined(self._speech_frames),
                    self._labels,
                ),
                daemon=True,
            ).start()
        # A fading syllable can count as several quiet packets before a
        # true silent gap begins. Require a full second of *complete*
        # near-silent packets, plus one for the unknown frame alignment.
        return (
            ended
            and self._pause >= self._GUARD
            and (not self._silent or self._silent >= 21)
        )

    def _complete(self, transcript, other, label):
        if self._scratch is None or len(self._speech_frames) > 400:
            super()._complete(transcript, other, label)
            return
        self._emit("clear")
        self._active_check = (self._scratch, transcript, other)
        self._emit("partial", "Checking speech locally…")
        self._speech_frames.clear()
        self._ring.clear()
        self._scratch = None
