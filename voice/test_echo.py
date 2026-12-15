"""Signal checks without speech recognition, a microphone or a speaker."""

import unittest

try:
    import numpy as np
except ModuleNotFoundError:
    np = None

from .echo import EchoSuppressor, SpeakerReference


@unittest.skipIf(np is None, "Install the optional voice requirements")
class EchoTest(unittest.TestCase):
    def setUp(self):
        self.rate = 16000
        self.speaker = SpeakerReference()
        self.filter = EchoSuppressor(self.speaker, self.rate)
        self.rng = np.random.default_rng(127)

    def play(self, at):
        mono = self.rng.integers(-2000, 2000, size=800, dtype=np.int16)
        stereo = np.repeat(mono, 6)
        self.speaker.append(stereo.tobytes(), 48000, 2, at)
        return mono.astype(np.float32) * 0.5

    def prime(self):
        for at in (0.0, 0.05):
            echo = self.play(at)
            self.filter.filter(echo.astype(np.int16).tobytes(), at + 0.08)
        self.assertEqual(self.filter.filtered_frames, 2)

    def test_preserve_louder_voice_over_playback(self):
        self.prime()
        echo = self.play(0.1)
        voice = 6000 * np.sin(np.arange(800) * 2 * np.pi * 210 / self.rate)
        mixed = np.rint(echo + voice).astype(np.int16).tobytes()
        result = self.filter.filter(mixed, 0.18)
        difference = np.frombuffer(result, dtype=np.int16) - voice
        self.assertLess(np.std(difference), 5)

    def test_unrelated_audio_does_not_increment_count(self):
        self.prime()
        self.play(0.1)
        mic = self.rng.integers(-200, 200, size=800, dtype=np.int16).tobytes()
        self.assertIs(self.filter.filter(mic, 0.18), mic)
        self.assertEqual(self.filter.filtered_frames, 2)

    def test_no_stale_fit_after_gap_or_clock_reversal(self):
        for at in (1.1, -0.2):
            with self.subTest(at=at):
                self.setUp()
                self.prime()
                echo = self.play(at)
                voice = self.rng.normal(0, 4000, 800)
                mic = (voice + echo).astype(np.int16).tobytes()
                self.assertIs(self.filter.filter(mic, at + 0.08), mic)

    def test_broadband_playback_between_coarse_delay_steps(self):
        for rate in (16000, 44100, 48000):
            with self.subTest(rate=rate):
                speaker = SpeakerReference()
                suppressor = EchoSuppressor(speaker, rate)
                # Delay by an odd number of samples to exercise every rate.
                delay = (rate // 10 + 1) / rate
                for i in range(5):
                    signal = self.rng.integers(
                        -5000, 5000, size=rate // 20, dtype=np.int16
                    )
                    speaker.append(np.repeat(signal, 2).tobytes(), rate, 2, i / 20)
                    mic = (signal * 0.6 + self.rng.normal(0, 40, len(signal))).astype(
                        np.int16
                    )
                    result = suppressor.filter(mic.tobytes(), i / 20 + delay)
                    self.assertLess(np.std(np.frombuffer(result, dtype=np.int16)), 50)
                self.assertEqual(suppressor.filtered_frames, 5)

    def test_two_reflections_track_through_a_long_interruption(self):
        rate = 24000
        frame = rate // 20
        count = 40 * frame
        speaker = SpeakerReference()
        suppressor = EchoSuppressor(speaker, rate)
        source = np.convolve(
            self.rng.normal(0, 9000, count), np.ones(17) / 17, mode="same"
        ).astype(np.int16)
        colored = np.convolve(source, [0.12, 0.30, 0.58])[:count]
        echo = np.zeros(count)
        for seconds, gain in ((0.060, 0.70), (0.083, 0.23), (0.114, -0.15)):
            delay = round(rate * seconds) + 1
            echo[delay:] += gain * colored[:-delay]

        onset = count // 2
        voice = np.zeros(count)
        voice[onset:] = 5000 * np.sin(np.arange(count - onset) * 2 * np.pi * 223 / rate)
        mic = (voice + echo + self.rng.normal(0, 55, count)).astype(np.int16)
        result = []
        for i in range(0, count, frame):
            speaker.append(source[i : i + frame].tobytes(), rate, 1, i / rate)
            pcm = suppressor.filter(mic[i : i + frame].tobytes(), i / rate)
            result.append(np.frombuffer(pcm, dtype=np.int16))
        error = np.concatenate(result)[onset:] - voice[onset:]
        self.assertLess(np.sqrt(np.mean(error**2)), 90)

    def test_disabled_reference_drops_buffer(self):
        self.prime()
        self.speaker.enable(False)
        mic = self.play(0.1).astype(np.int16).tobytes()
        self.assertIs(self.filter.filter(mic, 0.18), mic)
        self.speaker.enable(True)
        self.assertIsNone(self.speaker.samples(np, 0, 3200, self.rate))
