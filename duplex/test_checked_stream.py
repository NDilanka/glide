"""A pending verification cannot override the next request or an interruption."""

import json
import os
import shutil
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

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

    def test_checked_preview_tracks_both_partial_readings(self):
        self.s._names = [("menu", "Menu"), ("toolbar", "Toolbar")]
        self.s._open_reader = Mock()
        self.s._quiet = self.s._preview_rest_frames
        self.s._preview_levels.extend([0] * self.s._quiet)

        def update(scene, free, **kwargs):
            self.s._open_reader.PartialResult.return_value = json.dumps(
                {"partial": free}
            )
            self.s._show(scene, **kwargs)
            return [(e.kind, e.text) for e in self.s.poll() if e.kind != "partial"]

        for free in (
            "",
            "menu",
            "she said show menu",
            "show toolbar",
            "do not show menu",
        ):
            self.assertEqual(update("show menu", free), [])
        self.assertEqual(update("show menu", "show menu"), [("preview", "Menu")])
        self.assertEqual(update("show menu", "show menu or"), [("clear", "")])
        self.assertEqual(update("show menu actually", "show menu"), [])
        self.assertEqual(
            update("show menu actually toolbar", "show menu actually toolbar"),
            [("preview", "Toolbar")],
        )
        self.assertEqual(
            update("show menu actually toolbar", "show menu actually open toolbar"),
            [("clear", "")],
        )
        # A changing first interpretation can still have an unambiguous repair.
        self.assertEqual(
            update("show menu actually toolbar", "show the meal actually toolbar"),
            [("preview", "Toolbar")],
        )
        self.assertEqual(
            update(
                "show menu actually toolbar", "show menu and toolbar actually toolbar"
            ),
            [("clear", "")],
        )
        self.assertEqual(update("show toolbar", "show toolbar", finished=True), [])

    def test_fleeting_agreement_in_running_speech_waits(self):
        self.s._names = [("menu", "Menu")]
        self.s._open_reader = Mock()
        self.s._open_reader.PartialResult.return_value = '{"partial": "find menu"}'
        for frame in range(4):
            self.s._frames = frame
            self.s._show("find menu")
            self.s._end_of_turn(2000, "find menu", False)
        self.assertFalse(any(e.kind == "preview" for e in self.s.poll()))
        self.s._show("find menu and")
        self.assertFalse(any(e.kind == "preview" for e in self.s.poll()))

    def test_resumed_voice_does_not_release_a_label_first_heard_in_a_pause(self):
        self.s._names = [("menu", "Menu")]
        self.s._open_reader = Mock()

        def frame(rms, scene, free):
            self.s._open_reader.PartialResult.return_value = json.dumps(
                {"partial": free}
            )
            self.s._frames += 1
            self.s._show(scene)
            self.s._update_endpoint(rms, scene, False)

        frame(3000, "find", "find")
        for _ in range(3):
            frame(0, "find menu", "find the")
        frame(0, "find menu", "find menu")
        # The decoder can repeat its last partial while processing new audio.
        for _ in range(7):
            frame(2200, "find menu", "find menu")
        frame(1800, "find menu or", "find menu or")
        self.assertFalse(any(e.kind == "preview" for e in self.s.poll()))

    def test_revised_opening_waits_but_a_corroborated_repair_can_redirect(self):
        self.s._names = [("menu", "Menu"), ("toolbar", "Toolbar")]
        self.s._open_reader = Mock()
        self.s._show("finding")
        self.s._open_reader.PartialResult.return_value = '{"partial":"find menu"}'
        for frame in range(5):
            self.s._frames = frame
            self.s._show("find menu")
        self.assertFalse(any(e.kind == "preview" for e in self.s.poll()))
        revised = "find menu actually toolbar"
        self.s._open_reader.PartialResult.return_value = json.dumps(
            {"partial": revised}
        )
        for frame in (5, 6):
            self.s._frames = frame
            self.s._show(revised)
        self.assertEqual(
            [e.text for e in self.s.poll() if e.kind == "preview"], ["Toolbar"]
        )

    def test_soft_speech_resuming_at_the_endpoint_restarts_quiet_guard(self):
        # Fade into a steady pause after a loud request. The next word can
        # rise above that pause while remaining below the speech-relative gate.
        for floor, resumed in ((0, 8), (40, 72)):
            with self.subTest(floor=floor):
                self.s._reset_turn()
                self.assertFalse(self.s._end_of_turn(3500, "find reports", False))
                for _ in range(15):
                    self.assertFalse(self.s._end_of_turn(floor, "find reports", False))
                self.assertFalse(self.s._end_of_turn(resumed, "find reports", False))
                self.assertFalse(
                    self.s._end_of_turn(2500, "find reports actually", True)
                )

    def test_fading_speech_is_not_part_of_the_settled_room_floor(self):
        self.assertFalse(self.s._end_of_turn(4000, "find reports", False))
        for level in [490, 280, 180, 90] + [35] * 12:
            self.assertFalse(self.s._end_of_turn(level, "find reports", False))
        self.assertFalse(self.s._end_of_turn(35, "find reports", False))
        self.assertTrue(self.s._end_of_turn(35, "find reports", False))

    def test_isolated_dip_in_room_noise_does_not_delay_the_endpoint(self):
        self.assertFalse(self.s._end_of_turn(3200, "show menu", False))
        levels = [38, 40, 34, 39, 41, 37, 35, 4, 39, 41, 40, 36, 38, 40, 39, 37]
        for level in levels[:-1]:
            self.assertFalse(self.s._end_of_turn(level, "show menu", False))
        self.assertTrue(self.s._end_of_turn(levels[-1], "show menu", False))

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
    def test_live_repair_previews_with_shifted_audio_packets(self):
        from vosk import Model, SetLogLevel

        from voice.test_followup import synthesize_question

        from .check_confirmed_steering import replay
        from .stream_types import Scene

        SetLogLevel(-2)
        model = Model(os.environ["GLIDE_VOSK_MODEL"])
        scene = Scene(
            1, b"", ("Menu", "Toolbar", "Calendar", "Settings", "Downloads", "Messages")
        )
        clip = synthesize_question(24000, "show the menu actually the toolbar", "slt")
        verifier = Verifier()
        verifier.go.set()
        verifier.output = ("Show the menu actually the toolbar", "Toolbar")
        for offset_ms in (0, 35):
            with self.subTest(offset_ms=offset_ms):
                pcm = bytes(48 * offset_ms) + clip
                pcm += bytes(-len(pcm) % 2400)
                events = replay(model, verifier, scene, pcm)
                self.assertEqual(
                    [e.text for e in events if e.kind == "preview"],
                    ["Menu", "Toolbar"],
                )

    def test_reviewed_direct_preview_precedes_clearing_by_visible_packets(self):
        from vosk import Model, SetLogLevel

        from voice.test_followup import synthesize_question

        from .review_stream import ReviewStream
        from .stream_types import Scene

        SetLogLevel(-2)
        model = Model(os.environ["GLIDE_VOSK_MODEL"])
        clip = synthesize_question(24000, "show the toolbar", "slt")
        scene = Scene(1, b"", ("Menu", "Toolbar", "Calendar", "Settings"))
        verifier = Verifier()
        verifier.go.set()
        verifier.output = ("Show the toolbar", "Toolbar")
        for offset_ms in (0, 35):
            with self.subTest(offset_ms=offset_ms):
                stream = ReviewStream(model, verifier, consent=True)
                self.addCleanup(stream.close)
                stream.scene(scene)
                pcm = bytes(48 * offset_ms) + clip
                shown = cleared = None
                for i in range(0, len(pcm), 2400):
                    stream.audio(pcm[i : i + 2400].ljust(2400, b"\0"))
                    for event in stream.poll():
                        if event.kind == "preview" and event.text == "Toolbar":
                            shown = i
                        elif (
                            event.kind == "clear"
                            and shown is not None
                            and cleared is None
                        ):
                            cleared = i
                self.assertIsNotNone(shown)
                self.assertIsNotNone(cleared)
                self.assertGreaterEqual(cleared - shown, 2 * 2400)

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
