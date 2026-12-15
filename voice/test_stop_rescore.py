import threading
import unittest

from .session import VoiceSession
from .stop_rescore import StopRescorer


class NoiseConfirmationTest(unittest.TestCase):
    def test_buffer_bounds_and_segment_reset(self):
        rescorer = StopRescorer(None, 16000, ())
        block = bytes(1600)
        for _ in range(200):
            rescorer.feed(block, -51)
        self.assertEqual(len(rescorer.blocks), 16000)
        for _ in range(81):
            rescorer.feed(block, -23)
        self.assertTrue(rescorer.overflow)
        self.assertFalse(rescorer.confirms("glide stop"))
        self.assertFalse(rescorer.blocks)
        rescorer.clear()
        rescorer.feed(block, -21)
        self.assertEqual(rescorer.blocks, block)
        self.assertFalse(rescorer.overflow)

    def test_confirmation_requires_current_target_and_original_words(self):
        session = VoiceSession(vocabulary="catalog")
        target = threading.Event()
        session.arm(target)
        result = {
            "text": "glide cancel",
            "result": [{"word": "glide", "conf": 0.7}, {"word": "cancel", "conf": 1.0}],
        }
        session._accept(session._generation - 1, result, noise_confirmed=True)
        self.assertFalse(target.is_set())
        revoked = threading.Event()
        revoked.set()
        session._accept(session._generation, result, revoked, noise_confirmed=True)
        self.assertFalse(target.is_set())
        result["result"][1]["word"] = "cancelled"
        session._accept(session._generation, result, noise_confirmed=True)
        self.assertFalse(target.is_set())
        result["result"][1]["word"] = "cancel"
        session._accept(session._generation, result, noise_confirmed=True)
        self.assertTrue(target.is_set())
        self.assertTrue(session.events.get_nowait().noise_confirmed)
        session.disarm()
        session._accept(session._generation, result, noise_confirmed=True)
        self.assertTrue(session.events.empty())
        session.close()
