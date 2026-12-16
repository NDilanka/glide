"""A pending verification cannot override the next request or an interruption."""

import os
import shutil
import threading
import unittest
from pathlib import Path

from .checked_stream import CheckedStream


class Verifier:
    def __init__(self):
        self.enter = threading.Event()
        self.go = threading.Event()
        self.output = ("Show Menu", "Menu")

    def verify(self, pcm, labels):
        self.enter.set()
        self.go.wait(2)
        return self.output


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.verify = Verifier()
        self.addCleanup(self.verify.go.set)
        self.s = CheckedStream(None, self.verify, consent=True)
        self.s._labels = ("Menu", "Toolbar")
        self.s._revision = 1
        self.addCleanup(self.s.close)

    def submit(self, free="show menu"):
        self.s._complete("show menu", free, "Menu")
        self.assertTrue(self.verify.enter.wait(1))
        self.assertFalse(any(e.kind == "final" for e in self.s.poll()))

    def finish(self):
        self.verify.go.set()
        self.s._job.result(1)
        return [e.text for e in self.s.poll() if e.kind == "final"]

    def test_corroborated(self):
        self.submit()
        self.assertEqual(self.finish(), ["Menu"])

    def test_conflicting_target(self):
        self.submit("show toolbar")
        self.assertEqual(self.finish(), [])

    def test_low_confidence(self):
        self.verify.output = ("", "")
        self.submit()
        self.assertEqual(self.finish(), [])

    def test_new_speech(self):
        self.submit()
        self.s._emit("speech")
        self.assertEqual(self.finish(), [])

    def test_stop(self):
        self.submit()
        self.s.interrupt()
        self.assertEqual(self.finish(), [])

    def test_no_job_queue(self):
        self.submit()
        first = self.s._job
        self.s._emit("speech")
        self.s._complete("show toolbar", "show toolbar", "Toolbar")
        self.assertIs(self.s._job, first)
        self.assertEqual(self.finish(), [])

    def test_sustained_noise_floor_after_loud_speech(self):
        self.assertFalse(self.s._end_of_turn(4000, "show menu", True))
        for _ in range(15):
            self.assertFalse(self.s._end_of_turn(340, "show menu", False))
        self.assertTrue(self.s._end_of_turn(340, "show menu", False))

    def test_quiet_speech_over_steady_room_floor_completes_without_endpoint(self):
        import numpy as np

        rng = np.random.default_rng(97)
        for level in [630] * 8 + [1300, 1800, 2400]:
            frame = rng.normal(0, level, 1200).astype("<i2").tobytes()
            self.s._ring.append(frame)
        self.s._emit("speech")
        self.assertFalse(self.s._end_of_turn(2400, "where is", False))
        for _ in range(15):
            self.assertFalse(self.s._end_of_turn(636, "where is the menu", False))
        self.assertTrue(self.s._end_of_turn(636, "where is the menu", False))
        self.s._reset_turn()
        self.assertEqual(self.s._ambient, 0)

    def test_floor_requires_a_clear_speech_rise_and_a_quiet_tail(self):
        self.s._ambient = 600
        for _ in range(24):
            self.assertFalse(self.s._end_of_turn(600, "show menu", True))
        self.assertFalse(self.s._end_of_turn(2500, "show menu", True))
        for _ in range(24):
            self.assertFalse(self.s._end_of_turn(830, "show menu", True))

    def test_do_not_finish_an_ongoing_repair_at_decoder_endpoint(self):
        self.assertFalse(self.s._end_of_turn(2300, "show menu actually", True))
        for _ in range(20):
            self.assertFalse(self.s._end_of_turn(50, "show menu actually", True))
        self.assertFalse(self.s._end_of_turn(2100, "show menu actually toolbar", True))


@unittest.skipUnless(
    os.environ.get("GLIDE_VOSK_MODEL")
    and os.environ.get("GLIDE_WHISPER_MODEL")
    and shutil.which("ffmpeg"),
    "requires local Vosk, Whisper and FFmpeg with Flite",
)
class NoisyAudioTests(unittest.TestCase):
    def test_short_requests_and_controls_over_stationary_background(self):
        import numpy as np
        from vosk import Model, SetLogLevel

        from voice.test_followup import synthesize_question

        from .check_confirmed_steering import replay
        from .steer_verify import Verifier
        from .stream_types import Scene

        SetLogLevel(-2)
        model = Model(os.environ["GLIDE_VOSK_MODEL"])
        verifier = Verifier(Path(os.environ["GLIDE_WHISPER_MODEL"]))
        labels = ("Menu", "Toolbar", "Calendar", "Settings", "Downloads", "Messages")
        scene = Scene(1, b"", labels)
        for phrase, voice, target in (
            ("show the menu", "kal", "Menu"),
            ("find the calendar", "slt", "Calendar"),
            ("where is the toolbar", "slt", "Toolbar"),
            ("do not show the menu", "kal", ""),
            ("show the menu or the calendar", "slt", ""),
            ("click the toolbar", "slt", ""),
        ):
            with self.subTest(phrase=phrase):
                pcm = synthesize_question(24000, phrase, voice)
                pcm += bytes(-len(pcm) % 2400)
                speech = np.frombuffer(pcm, dtype="<i2")
                noise = np.random.default_rng(1992).normal(0, 450, len(speech))
                mixed = np.rint(0.4 * speech + noise).clip(-32768, 32767)
                events = replay(model, verifier, scene, mixed.astype("<i2").tobytes())
                self.assertEqual(sum(e.kind == "end" for e in events), 1)
                self.assertEqual(
                    [
                        (e.kind, e.text)
                        for e in events
                        if e.kind in ("final", "suggest")
                    ],
                    [("final", target)] if target else [],
                )
