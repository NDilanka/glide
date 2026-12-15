"""Session boundaries for wake-word-free, playback-only questions."""

import sys
import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from .session import VoiceSession, _StopCandidate
from .speech import _Playback


class ConversationTests(unittest.TestCase):
    def test_config_and_review_scope(self):
        with self.assertRaises(ValueError):
            VoiceSession(vocabulary="hybrid", question_model="unused")
        with closing(VoiceSession(vocabulary="hybrid")) as v:
            with self.assertRaises(ValueError):
                v.set_yield_on_voice(True, followups=True)
            with self.assertRaises(TypeError):
                v.set_yield_on_voice(1)
        with (
            closing(VoiceSession(vocabulary="hybrid", review_questions=True)) as v,
            self.assertRaises(ValueError),
        ):
            v.set_yield_on_voice(False, followups=True)

    def test_cold_keyword_model_precedes_capture(self):
        events = []
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 44100}

        def open_device(**kwargs):
            events.append("capture")
            return device.stream

        device.RawInputStream.side_effect = open_device
        device.stream.__enter__ = Mock(return_value=device)
        device.stream.__exit__ = Mock(return_value=False)
        with (
            closing(
                VoiceSession(
                    vocabulary="hybrid", spotter_model="model", echo_suppression=False
                )
            ) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", return_value=Mock()),
            patch.object(
                voice, "_prepare_spotter", side_effect=lambda: events.append("prepare")
            ),
        ):
            voice.start(consent=True)
            worker = voice._capture
            try:
                self.assertEqual(voice.events.get(timeout=3).kind, "ready")
                self.assertEqual(events, ["prepare", "capture"])
            finally:
                voice.disable_input()
                worker.join(2)

    def test_late_audio_cannot_quiet_new_playback(self):
        with closing(VoiceSession(vocabulary="catalog")) as voice:
            first = voice._speech._playback = _Playback(-16, None, dac_window=(1, 2))
            second = voice._speech._playback = _Playback(-16, None, dac_window=(2, 3))
            with patch("voice.speech.time.perf_counter", return_value=2.2):
                self.assertFalse(voice._speech.interrupt(first))
                self.assertIsNone(voice._speech.interruptible(1.99))
                self.assertFalse(second.cancelled.is_set())
                self.assertTrue(voice._speech.interrupt(second))

    def test_between_output_callbacks(self):
        for delay, final, expected in (
            (0.002, False, True),
            (0.002, True, False),
            (0.12, False, False),
        ):
            with (
                self.subTest(delay=delay, final=final),
                closing(VoiceSession()) as voice,
            ):
                speaker = voice._speech
                current = speaker._playback = _Playback(
                    -16, None, dac_window=(4, 5), final_buffer=final
                )
                self.assertIs(speaker.interruptible(4.95), current)
                self.assertIsNone(speaker.interruptible(5.001))
                with patch("voice.speech.time.perf_counter", return_value=5 + delay):
                    self.assertEqual(speaker.interrupt(current), expected)
                self.assertEqual(current.cancelled.is_set(), expected)

    def test_followup_is_bound_to_opt_in_playback_and_turn(self):
        for boundary in (
            "mic",
            "stop",
            "mute",
            "replace",
            "playback",
            "gap",
            "mode",
            "end",
            "none",
        ):
            with self.subTest(boundary=boundary):
                self.check_boundary(boundary)

    def check_boundary(self, boundary):
        with (
            closing(VoiceSession(vocabulary="hybrid", review_questions=True)) as voice,
            patch("voice.speech.time.perf_counter", return_value=5),
            patch("voice.activity.SpeechActivity") as detector,
            patch("voice.followup.Followup") as decoder,
        ):
            target, capture = threading.Event(), threading.Event()
            voice.set_yield_on_voice(True, followups=True)
            voice.arm(target)
            generation = voice._generation
            candidate = _StopCandidate()
            args = (candidate, generation, target, capture, bytes(1600), None, 4.95)
            voice._conversation(*args)
            detector.assert_not_called()
            voice._speech._playback = _Playback(-16, None, dac_window=(3, 10))
            detector.return_value.onset_ms = 150
            detector.return_value.feed.side_effect = [False] * 14 + [True]
            decoder.return_value.expired = False
            preroll_done = threading.Event()

            def feed(block):
                if decoder.return_value.feed.call_count == 10:
                    preroll_done.set()

            decoder.return_value.feed.side_effect = feed
            for _ in range(15):
                voice._conversation(*args)
            self.assertTrue(preroll_done.wait(2))
            self.assertEqual(decoder.return_value.feed.call_count, 10)
            event = voice.events.get_nowait()
            self.assertEqual((event.kind, event.latency_ms), ("yield", 150))
            self.assertFalse(voice.disarm_finished(target))
            self.assertFalse(target.is_set())
            self.assertFalse(voice.playback_pending())
            if boundary == "mic":
                voice.disable_input()
            elif boundary == "stop":
                target.set()
            elif boundary == "mute":
                voice.dismiss_followup()
            elif boundary == "replace":
                voice.arm(threading.Event())
            elif boundary == "playback":
                with patch.object(voice._speech, "speak_text"):
                    voice.speak_text(
                        "A replacement reply.", consent=True, target=target
                    )
            elif boundary == "gap":
                with voice._state:
                    voice._boundary()
            elif boundary == "mode":
                voice.set_yield_on_voice(False)
            elif boundary == "end":
                voice.close()
            decoder.return_value.feed.side_effect = None
            decoder.return_value.feed.return_value = "where is the menu"
            voice._conversation(*args)
            voice._followup_worker.thread.join(2)
            self.assertFalse(voice._followup_worker.thread.is_alive())
            voice._advance_followup(candidate, generation, target, capture)
            if boundary == "none":
                answer = voice.events.get_nowait()
                self.assertEqual(answer.kind, "followup")
                self.assertIs(answer.target, target)
                self.assertFalse(target.is_set())
            self.assertTrue(voice.events.empty())
