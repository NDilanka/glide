"""Verify acoustic evidence and detector lifetime without opening audio devices."""

import unittest
import wave
from pathlib import Path

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

from .activity import SpeechActivity


@unittest.skipIf(np is None, "Install the optional voice requirements")
class SpeechActivityTest(unittest.TestCase):
    def setUp(self):
        self.detector = SpeechActivity()
        fixture = Path(__file__).with_name("fixtures") / "stop.wav"
        with wave.open(str(fixture), "rb") as audio:
            self.rate = audio.getframerate()
            audio.setpos(round(0.45 * self.rate))
            self.frames = [audio.readframes(self.rate // 20) for _ in range(3)]

    def feed(self, frames):
        return [self.detector.feed(frame, self.rate) for frame in frames]

    def test_latches_until_quiet(self):
        self.assertEqual(self.feed(self.frames), [False, False, True])
        self.assertEqual(self.detector.onset_ms, 150)
        self.assertFalse(any(self.feed(self.frames * 2)))
        silence = bytes(len(self.frames[0]))
        self.assertFalse(any(self.feed([silence] * 4)))
        self.assertEqual(self.feed(self.frames), [False, False, True])

    def test_reset_discards_partial_evidence(self):
        self.assertFalse(any(self.feed(self.frames[:2])))
        self.detector.reset()
        self.assertEqual(self.detector.onset_ms, 0)
        self.assertEqual(self.feed(self.frames), [False, False, True])

    def test_dc_impulse_and_repeated_frame(self):
        size = self.rate // 20
        impulse = np.zeros(size, dtype="<i2")
        impulse[size // 2] = 30000
        for frame in (b"\x00\x08" * size, impulse.tobytes(), self.frames[1]):
            self.detector.reset()
            self.assertFalse(any(self.feed([frame] * 5)))

    def test_rejects_weak_correlated_residue(self):
        for frame in self.frames:
            attenuated = (np.frombuffer(frame, "<i2") * 0.15).astype("<i2")
            self.assertFalse(
                self.detector.feed(attenuated.tobytes(), self.rate, raw=frame)
            )

    def test_moving_echo_regression(self):
        from .challenge import ROOMS, Trial, _filter, _mix

        room = ROOMS["moving"]
        trial = Trial("echo-moving", None, "moving", 703)
        mic, reference, speaker_rate = _mix(trial, room)
        filtered, _ = _filter(mic, reference, room.rate, speaker_rate)
        block = 2 * (room.rate // 20)
        self.assertFalse(
            any(
                self.detector.feed(filtered[pos : pos + block], room.rate)
                for pos in range(0, len(filtered), block)
            )
        )
