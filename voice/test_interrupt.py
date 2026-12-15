"""Regression checks for per-job audio telemetry and playback levels."""

import json
import queue
import threading
import unittest
from array import array
from types import SimpleNamespace
from unittest.mock import patch

from .session import AudioDiagnostics, VoiceSession, _StopCandidate
from .speech import SpeechOutput, _Playback


class InterruptionTest(unittest.TestCase):
    def test_category_and_generation(self):
        session = VoiceSession(diagnostics=True)
        target = threading.Event()
        session.arm(target)
        old = session._generation
        session._accept(old, {"text": "light stop"})
        self.assertEqual(session.diagnostics().outcome(), "near_match")
        result = {"text": "glide stop", "result": [{"conf": 0.9}, {"conf": 0.79}]}
        session._accept(old, result)
        self.assertEqual(session.diagnostics().outcome(), "below_confidence")
        self.assertFalse(target.is_set())
        session.arm(threading.Event())
        session._accept(old, result)
        session._measure(old, -12, -12, _StopCandidate())
        self.assertEqual(session.diagnostics(), AudioDiagnostics())
        self.assertEqual(session.diagnostics().outcome(), "no_frames")
        self.assertNotIn("light stop", repr(session.diagnostics()))

    def test_duck_is_transient_and_never_dispatches(self):
        session = VoiceSession(vocabulary="catalog", diagnostics=True)
        stop = threading.Event()
        session.arm(stop)
        speaker = session._speech
        current = speaker._playback = _Playback(-14, None, dac_window=(1, 15))
        recognizer = SimpleNamespace(
            AcceptWaveform=lambda _: False,
            PartialResult=lambda: json.dumps({"partial": "glide"}),
        )
        candidate = _StopCandidate()
        with patch("voice.speech.time.perf_counter", return_value=10):
            for expected in (0, 10.8):
                session._consume(
                    recognizer,
                    candidate,
                    session._generation,
                    array("h", [1000] * 800).tobytes(),
                    threading.Event(),
                )
                self.assertEqual(current.duck_until, expected)
            self.assertTrue(speaker.playing())
            self.assertFalse(stop.is_set())
            self.assertTrue(session.diagnostics().ducked)
            self.assertEqual(session.diagnostics().signal_frames, 2)
            self.assertEqual(session.diagnostics().outcome(), "no_final_result")
            self.assertTrue(session.events.empty())
            session.silence()
            self.assertFalse(speaker.duck())

    def test_confirmation_cannot_supply_words_or_authority(self):
        session = VoiceSession(vocabulary="catalog")
        session._spotter = object()
        for text, confidence, verified, should_stop in (
            ("glide stop", 0.61, False, False),
            ("glide stop", 0.61, True, True),
            ("glide stop", 0.40, True, False),
            ("glide cancel", 0.61, True, False),
            ("glide cancel", 0.99, False, True),
            ("glide stop now", 0.95, True, False),
            ("light stop", 0.99, True, False),
            ("glide stopped", 0.99, True, False),
            ("glide plan archive atlas", 0.99, True, False),
        ):
            with self.subTest(text=text, confidence=confidence, verified=verified):
                stop = threading.Event()
                session.arm(stop)
                result = {
                    "text": text,
                    "result": [
                        {"conf": confidence if i == 0 else 1.0}
                        for i, _ in enumerate(text.split())
                    ],
                }
                session._accept(
                    session._generation - 1,
                    result,
                    keyword="glide stop" if verified else None,
                )
                self.assertFalse(stop.is_set())
                session._accept(
                    session._generation,
                    result,
                    keyword="glide stop" if verified else None,
                )
                self.assertEqual(stop.is_set(), should_stop)
                if should_stop:
                    event = session.events.get_nowait()
                    self.assertEqual(event.corroborated, confidence < 0.8)
                self.assertTrue(session.events.empty())

    def test_verifier_requires_strong_anchor_and_matching_phrase(self):
        session = VoiceSession(vocabulary="catalog")
        session._spotter = object()
        stop = threading.Event()
        session.arm(stop)
        result = {"text": "glide cancel", "result": [{"conf": 0.87}, {"conf": 0.77}]}
        session._accept(session._generation, result, keyword="glide cancel")
        self.assertFalse(stop.is_set())
        result["result"][0]["conf"] = 1.0
        session._accept(session._generation, result, keyword="glide stop")
        self.assertFalse(stop.is_set())
        session._accept(session._generation, result, keyword="glide cancel")
        self.assertTrue(stop.is_set())
        self.assertTrue(session.events.get_nowait().corroborated)

    def test_speaker_only_does_not_duck(self):
        speaker = SpeechOutput(queue.SimpleQueue(), None)
        speaker._playback = _Playback(0, None, dac_window=(1, 15))
        self.assertFalse(speaker.duck())

    def test_sensitive_stop_is_opt_in_and_never_grants_authority(self):
        with self.assertRaises(ValueError):
            VoiceSession(sensitive_stop=True)
        session = VoiceSession(vocabulary="catalog")
        stop = threading.Event()
        session.arm(stop)
        old = session._generation
        words = [{"conf": 0.4}, {"conf": 0.6}]
        uncertain = {"text": "glide cancel", "result": words}
        session._accept(old, uncertain)
        self.assertFalse(stop.is_set())
        session.set_sensitive_stop(True)
        session._accept(old, uncertain)
        for text in ("glide", "light cancel", "glide cancel now", "glide cancelled"):
            session._accept(session._generation, {"text": text, "result": words})
        session._accept(
            session._generation, {"text": "glide cancel", "result": words[:1]}
        )
        self.assertFalse(stop.is_set())
        self.assertTrue(session.events.empty())
        for _ in range(2):
            session._accept(session._generation, uncertain)
        self.assertTrue(stop.is_set())
        event = session.events.get_nowait()
        self.assertTrue(event.precautionary)
        self.assertFalse(event.corroborated)
        self.assertIs(event.target, stop)
        self.assertTrue(session.events.empty())
        session.disarm()
        session._accept(session._generation, uncertain)
        self.assertTrue(session.events.empty())
        session.set_sensitive_stop(False)
        session.arm(threading.Event())
        session._accept(session._generation, uncertain)
        self.assertTrue(session.events.empty())
        session.close()
