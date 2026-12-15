import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from .session import STOP_NEAR_MATCHES, VoiceSession
from .speech import _Playback


def result(text, confidence=0.9):
    return {
        "text": text,
        "result": [{"word": word, "conf": confidence} for word in text.split()],
    }


class PrecautionaryHaltTest(unittest.TestCase):
    def test_default_and_exact_sensitive_setting_keep_existing_policy(self):
        for sensitive in (False, True):
            with closing(
                VoiceSession(vocabulary="catalog", sensitive_stop=sensitive)
            ) as voice:
                target = threading.Event()
                voice.arm(target)
                for phrase in STOP_NEAR_MATCHES:
                    voice._accept(voice._generation, result(phrase))
                self.assertFalse(target.is_set())
                self.assertTrue(voice.events.empty())
        with self.assertRaises(ValueError):
            VoiceSession(near_match_halt=True)
        with self.assertRaises(TypeError):
            VoiceSession(vocabulary="catalog", near_match_halt="off")

    def test_only_complete_confusable_utterance_after_real_endpoint(self):
        with closing(VoiceSession(vocabulary="hybrid", near_match_halt=True)) as voice:
            target = threading.Event()
            voice.arm(target)
            near = result("light stop")
            voice._accept(voice._generation, near, partial=True)
            voice._accept(voice._generation, near, endpoint=False)
            for text in (
                "light",
                "stop",
                "don't say light stop",
                "light stop tomorrow",
                "approve",
                "glide plan",
            ):
                voice._accept(voice._generation, result(text))
            voice._accept(voice._generation, result("light stop", 0.49))
            voice._accept(
                voice._generation,
                {"text": "light stop", "result": result("light shop")["result"]},
            )
            self.assertFalse(target.is_set())
            self.assertTrue(voice.events.empty())
            for phrase in STOP_NEAR_MATCHES:
                target = threading.Event()
                voice.arm(target)
                voice._accept(voice._generation, result(phrase))
                self.assertTrue(target.is_set())
                event = voice.events.get_nowait()
                self.assertTrue(event.near_match_halt and event.precautionary)
                self.assertFalse(event.corroborated or event.text or event.partial_stop)
            target = threading.Event()
            voice.arm(target)
            voice._accept(voice._generation, result("glide cancel"))
            exact = voice.events.get_nowait()
            self.assertFalse(exact.near_match_halt or exact.precautionary)

    def test_revocation_boundaries_and_playback_shutdown(self):
        with closing(VoiceSession(vocabulary="catalog", diagnostics=True)) as voice:
            target = threading.Event()
            voice.arm(target)
            old = voice._generation
            voice.set_near_match_halt(True)
            voice._accept(old, result("glide stopped"))
            voice.set_near_match_halt(False)
            voice._accept(voice._generation, result("glide stopped"))
            voice.set_near_match_halt(True)
            revoked = threading.Event()
            revoked.set()
            voice._accept(voice._generation, result("glide stopped"), revoked)
            self.assertFalse(target.is_set())
            next_target = threading.Event()
            old = voice._generation
            voice.arm(next_target)
            voice._accept(old, result("glide stopped"))
            self.assertFalse(next_target.is_set())
            self.assertTrue(voice.events.empty())
            speech = voice._speech
            current = _Playback(-14, None, dac_window=(2, 15))
            current.process = Mock()
            current.process.poll.return_value = None
            speech._playback = current
            with patch("voice.speech.time.perf_counter", return_value=7):
                for _ in range(2):
                    voice._accept(voice._generation, result("glide stopped"))
            event = voice.events.get_nowait()
            self.assertIs(event.target, next_target)
            self.assertTrue(event.speech_interrupted and next_target.is_set())
            self.assertTrue(current.cancelled.is_set())
            current.process.kill.assert_called_once_with()
            self.assertEqual(voice.diagnostics().outcome(), "precautionary_near_match")
            self.assertFalse(voice.diagnostics().matched)
            self.assertFalse(speech.playing())
            voice.disarm()
            voice._accept(voice._generation, result("glide stopped"))
            self.assertTrue(voice.events.empty())
