"""Microphone revocation during native decoder initialization and device closure."""

import sys
import threading
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession


class InputShutdownTests(unittest.TestCase):
    def test_restart_waits_for_previous_stream_exit(self):
        closing_stream, released = threading.Event(), threading.Event()
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}

        @contextmanager
        def stream(**options):
            try:
                yield SimpleNamespace(active=True)
            finally:
                closing_stream.set()
                released.wait(5)

        device.RawInputStream.side_effect = stream
        with (
            closing(VoiceSession(echo_suppression=False)) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", return_value=Mock()),
        ):
            self.assertTrue(voice.wait_for_input_stop(0))
            voice.start(consent=True)
            try:
                self.assertEqual(voice.events.get(timeout=2).kind, "ready")
                self.assertFalse(voice.wait_for_input_stop(0))
                voice.disable_input()
                self.assertTrue(closing_stream.wait(2))
                self.assertFalse(voice.wait_for_input_stop(0))
                with self.assertRaises(RuntimeError):
                    voice.start(consent=True)
                device.RawInputStream.assert_called_once()
            finally:
                released.set()
                voice.disable_input()
                self.assertTrue(voice.wait_for_input_stop(2))
            voice.start(consent=True)
            try:
                self.assertEqual(voice.events.get(timeout=2).kind, "ready")
                self.assertEqual(device.RawInputStream.call_count, 2)
            finally:
                voice.disable_input()
                self.assertTrue(voice.wait_for_input_stop(2))

    def test_close_during_spare_decoder_startup_never_opens_microphone(self):
        preparing, released = threading.Event(), threading.Event()
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}
        calls = 0

        def recognize(rate, *, armed):
            nonlocal calls
            calls += 1
            if calls == 2:
                preparing.set()
                released.wait(5)
            return Mock()

        with (
            closing(VoiceSession(vocabulary="hybrid", echo_suppression=False)) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", side_effect=recognize),
            patch.object(voice, "_candidate", return_value=Mock()),
        ):
            voice.set_hands_free(True)
            voice.start(consent=True)
            try:
                self.assertTrue(preparing.wait(2))
                voice.close()
                self.assertFalse(voice.wait_for_input_stop(0))
            finally:
                released.set()
                voice.disable_input()
                self.assertTrue(voice.wait_for_input_stop(2))
            device.RawInputStream.assert_not_called()
            self.assertTrue(voice.events.empty())
