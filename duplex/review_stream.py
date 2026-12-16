"""Overlap local verification with a pause in a single reviewed voice command."""

import re
from collections import deque
from concurrent.futures import Future
from threading import Thread

from .checked_stream import CheckedStream, _decode
from .paired_review import PairedTarget, PairedVerifier, combine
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
    _NOISY_GUARD = 35
    _LEAD = 6
    _preview_rest_frames = 18
    _retain_pending_audio = True

    def __init__(self, model, verifier, *, consent, extended_pauses=False):
        self._pending_frames = []
        self._deferred_pcm = None
        self.extended_pauses = extended_pauses is True
        super().__init__(model, verifier, consent=consent)

    def interrupt(self):
        self._pending_frames = []
        self._deferred_pcm = None
        super().interrupt()

    def audio(self, pcm):
        # A slow verification can outlast the usual rolling pre-roll. Preserve
        # any packets it would evict so a resumed verification never skips audio.
        # One extra packet records overflow for the existing 20-second refusal.
        if (
            self._pending_frames
            and len(self._ring) == self._ring.maxlen
            and len(self._pending_frames) <= 400
        ):
            self._pending_frames.append(self._ring[0])
        super().audio(pcm)

    def _emit(self, kind, text=""):
        if kind != "speech":
            return super()._emit(kind, text)
        self._deferred_pcm = None
        frames = self._pending_frames
        self._pending_frames = []
        if frames and self._active_check:
            _, first, other = self._active_check
            self._displaced_readings = (first, other)
            self._superseded = self._job
        super()._emit(kind, text)
        if self._displaced_readings:
            # CheckedStream has just opened the new utterance with its pre-roll.
            # Keep both sides of the boundary for independent verification.
            self._speech_frames[:0] = frames
            self._frames += len(frames)

    def _reset_turn(self):
        super()._reset_turn()
        self._scratch = None
        self._superseded = None
        self._displaced_readings = None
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
        # With steady room noise the relative counter can start on a fading
        # syllable. An opt-in extra 600 ms leaves time for a soft correction.
        # Separate requests can merge in this mode, so keep it off by default.
        return (
            ended
            and guarded
            and (
                not self.extended_pauses
                or self._silent >= 21
                or self._pause >= self._NOISY_GUARD
            )
        )

    def _start_decode(self, pcm):
        Thread(
            target=_decode,
            args=(self._job, self._verifier, pcm, self._labels),
            daemon=True,
        ).start()

    def _complete(self, transcript, other, label):
        if self._displaced_readings:
            previous, previous_free = self._displaced_readings

            # Two complete directions require separate reviews. Even a visible
            # label that literally contains the second direction is ambiguous.
            def requested(text):
                name, explicit = _reading(text, self._names)
                return name and explicit

            if (
                any(map(requested, self._displaced_readings))
                and any(map(requested, (transcript, other)))
                and not any(_REPAIR.match(_words(s)) for s in (transcript, other))
            ):
                self._emit("clear")
                self._emit("end")
                self._speech_frames.clear()
                self._ring.clear()
                return
            transcript = " ".join(filter(None, (previous, transcript)))
            other = " ".join(filter(None, (previous_free, other)))
        if self._retain_pending_audio and len(self._speech_frames) <= 400:
            self._pending_frames = self._speech_frames.copy()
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
            # A paired review may recover an unrecognized request opening.
            # Keep its final audio even if a superseded prefix is still
            # decoding. No prefix has authority to confirm the selection.
            and (
                label
                or isinstance(self._verifier, PairedVerifier)
                or decide(transcript, other, "", self._labels)
            )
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
        if isinstance(target, PairedTarget):
            primary = self._primary_decision(first, other, words, target.primary)
            return combine(first, other, words, target, self._labels, primary)
        return self._primary_decision(first, other, words, target)

    def _primary_decision(self, first, other, words, target):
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
        events = super().poll()
        if self._active_check is None:
            self._pending_frames = []
        return events


class ManualReviewStream(ReviewStream):
    """Listen through pauses until the user explicitly ends one request."""

    _retain_pending_audio = False

    def _end_of_turn(self, rms, text, endpoint):
        # Retain the normal preview evidence but never publish a verified
        # choice or start a speculative decode during a user's pause.
        self._update_endpoint(rms, text, endpoint)
        return False

    def finish_input(self):
        if self._closed or self._revision is None:
            return
        if not self._speaking:
            self._emit("end")
            return
        self._finish()

    def _complete(self, transcript, other, label):
        # Done seals both streaming reads. Without a grounded scene label, or
        # with a veto from the free reader, corroborate always clears. Keep
        # repeated cue handling on its existing independent verification path.
        names = [(key, name) for key, name in self._names if key]
        # Paired review can recover a garbled opening from agreement between
        # two full-utterance decoders. Neither one can reverse a veto.
        missing = not _reading(transcript, names)[0] and not isinstance(
            self._verifier, PairedVerifier
        )
        if not _REPEATED.search(_words(transcript)) and (
            missing or _unsafe(other, names, noisy=True)
        ):
            self._emit("clear")
            self._emit("end")
            self._speech_frames.clear()
            self._ring.clear()
            return
        super()._complete(transcript, other, label)

    def _verification_pcm(self):
        # Preserve natural gaps in the live readers. Trim only internal
        # all-zero frames for the independent full-turn decode.
        return _joined(self._speech_frames)
