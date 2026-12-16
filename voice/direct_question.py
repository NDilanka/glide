"""Transcribe one short playback interruption with a single offline decoder."""

from collections import deque

from .followup import _NEGATION, _REPORTED_SPEECH, _REVIEW_COMMAND, _question_text


class DirectQuestion:
    """Consume 50 ms mono PCM blocks, starting with the session's onset preroll."""

    def __init__(self, model, rate, verifier, *, probe=None, strict_review=False):
        self._rate = rate
        self._verifier = verifier
        self._probe = probe
        self._strict_review = (
            strict_review or getattr(verifier, "draft_only", False) is True
        )
        self.reset()

    def reset(self):
        self.expired = False
        self.suggestion = None
        self._preroll = deque(maxlen=10)
        self._audio = bytearray()
        self._blocks = 0
        self._quiet = 0
        self._voiced = 0
        self._peak_rms = 0.0
        self._tail = deque(maxlen=12)

    def _finish(self):
        import numpy as np

        self.expired = True
        # Retain 200 ms of the observed quiet after the final word. Whisper
        # accepts at most four seconds, so reject overlong speech whole.
        frame = self._rate // 20 * 2
        trim = max(0, self._quiet - 4) * frame
        pcm = self._audio[: len(self._audio) - trim]
        self._audio.clear()
        self._preroll.clear()
        if self._voiced < 3 or len(pcm) > 8 * self._rate or self._verifier is None:
            return None

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        samples -= samples.mean()
        peak = float(np.max(np.abs(samples)))
        if not peak:
            return None
        # Raise quiet microphones by a bounded amount without clipping peaks.
        samples *= max(1.0, min(8.0, 24576 / peak))
        pcm = np.rint(np.clip(samples, -32768, 32767)).astype("<i2").tobytes()
        heard, score = self._verifier.transcribe(pcm, self._rate)
        if self._probe is not None:
            self._probe({}, heard)
        if not heard or _REVIEW_COMMAND.search(heard) or _REPORTED_SPEECH.search(heard):
            return None
        question = _question_text(heard)
        # The token geometric mean is a review heuristic, not a calibrated
        # probability of a correct transcript. Unscored models only draft.
        confident = score is not None and 0.80 <= score <= 1.0
        if question and (
            not confident or self._strict_review or _NEGATION.search(question)
        ):
            self.suggestion = question
            return None
        return question

    def feed(self, data: bytes) -> str | None:
        if self.expired:
            return None
        import numpy as np

        self._blocks += 1
        if len(data) != self._rate // 20 * 2 or self._blocks > 160:
            self.expired = True
            self._audio.clear()
            self._preroll.clear()
            return None
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
        rms = float(samples.std())
        self._peak_rms = max(self._peak_rms, rms)
        active = rms >= max(70.0, self._peak_rms * 0.045)
        if self._audio:
            self._audio.extend(data)
        else:
            self._preroll.append(data)
            if active:
                self._audio.extend(b"".join(self._preroll))
                self._preroll.clear()
        # Steady background sound may never drop below the absolute gate.
        # Require a full 600 ms at a stable level far below the speech peak.
        # Keep the full signal for decoding, including the last quiet 200 ms.
        self._tail.append(rms)
        if len(self._tail) == 12 and self._voiced >= 3:
            high = max(self._tail)
            if 0 < high < self._peak_rms * 0.24 and min(self._tail) > 0.70 * high:
                self._quiet = len(self._tail)
                return self._finish()
        if active:
            self._voiced += 1
            self._quiet = 0
        elif self._audio:
            self._quiet += 1
            # Leave room for pauses between words and for the complete preroll.
            if self._quiet >= 12 and self._blocks >= 10:
                return self._finish()
        return None
