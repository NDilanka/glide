"""Qualification of the two-decoder stop codeword opt-in."""

import threading
import unittest
from contextlib import closing

from .session import STOP_CODEWORD, VoiceSession
from .test_precaution import result


class CodewordTest(unittest.TestCase):
    def test_requires_vocabulary_and_spotter(self):
        for options in ({"vocabulary": "catalog"}, {"spotter_model": "model"}):
            with self.assertRaises(ValueError):
                VoiceSession(codeword_stop=True, **options)

    def test_endpoint_agreement_and_armed_generation(self):
        options = {
            "vocabulary": "catalog",
            "spotter_model": "unused",
            "diagnostics": True,
        }
        with closing(VoiceSession(codeword_stop=True, **options)) as voice:
            target = threading.Event()
            old = voice._generation
            voice.arm(target)
            generation = voice._generation
            for text, confidence, keyword, extra in (
                (STOP_CODEWORD, 1, None, {}),
                (STOP_CODEWORD, 1, "glide stop", {}),
                (STOP_CODEWORD, 0.79, STOP_CODEWORD, {}),
                (STOP_CODEWORD, 1, STOP_CODEWORD, {"partial": True}),
                (STOP_CODEWORD, 1, STOP_CODEWORD, {"endpoint": False}),
                ("they said red panda", 1, STOP_CODEWORD, {}),
                ("red pandas", 1, STOP_CODEWORD, {}),
            ):
                voice._accept(
                    generation, result(text, confidence), keyword=keyword, **extra
                )
                self.assertFalse(target.is_set())
            voice._accept(old, result(STOP_CODEWORD), keyword=STOP_CODEWORD)
            malformed = result(STOP_CODEWORD)
            malformed["result"][0]["word"] = "bread"
            voice._accept(generation, malformed, keyword=STOP_CODEWORD)
            revoked = threading.Event()
            revoked.set()
            voice._accept(
                generation, result(STOP_CODEWORD), revoked, keyword=STOP_CODEWORD
            )
            self.assertFalse(target.is_set())
            self.assertEqual(voice.diagnostics().outcome(), "unconfirmed_codeword")
            for _ in range(2):
                voice._accept(generation, result(STOP_CODEWORD), keyword=STOP_CODEWORD)
            event = voice.events.get_nowait()
            self.assertTrue(
                event.corroborated and event.codeword_stop and target.is_set()
            )
            self.assertIs(event.target, target)
            self.assertTrue(voice.events.empty())
            voice.disarm()
            voice._accept(
                voice._generation, result(STOP_CODEWORD), keyword=STOP_CODEWORD
            )
            self.assertTrue(voice.events.empty())
        with closing(VoiceSession(**options)) as disabled:
            target = threading.Event()
            disabled.arm(target)
            disabled._accept(
                disabled._generation, result(STOP_CODEWORD), keyword=STOP_CODEWORD
            )
            self.assertFalse(target.is_set())

    def test_open_confirmation_requires_strong_primary_words(self):
        with closing(
            VoiceSession(
                vocabulary="hybrid", spotter_model="unused", codeword_stop=True
            )
        ) as voice:
            target = threading.Event()
            voice.arm(target)
            generation = voice._generation
            for confidence, extra in (
                (0.79, {}),
                (1, {"partial": True}),
                (1, {"endpoint": False}),
            ):
                voice._accept(
                    generation,
                    result(STOP_CODEWORD, confidence),
                    codeword_open_confirmed=True,
                    **extra,
                )
                self.assertFalse(target.is_set())
            voice._accept(
                generation, result(STOP_CODEWORD, 0.81), codeword_open_confirmed=True
            )
            event = voice.events.get_nowait()
            self.assertTrue(
                target.is_set()
                and event.codeword_stop
                and event.codeword_open_confirmed
            )
            self.assertFalse(event.corroborated)
