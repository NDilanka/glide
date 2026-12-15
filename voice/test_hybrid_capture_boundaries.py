"""A prepared open-vocabulary decoder cannot share audio across capture generations."""

import queue
import sys
import threading
import time
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession


class HybridCaptureBoundaryTests(unittest.TestCase):
    def test_first_armed_frame_proceeds_while_next_open_decoder_is_constructing(self):
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 44100}

        @contextmanager
        def stream(**kwargs):
            device.callback = kwargs["callback"]
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        new_open = []
        preparing, release = threading.Event(), threading.Event()
        consumed = queue.Queue()

        def recognize(rate, *, armed):
            recognizer = Mock()
            if not armed:
                new_open.append(recognizer)
                if len(new_open) == 3:
                    preparing.set()
                    release.wait(3)
            return recognizer

        def consume(recognizer, candidate, generation, *args, **kwargs):
            consumed.put((recognizer, candidate.revision, generation))

        def frame():
            time.sleep(0.06)  # A 50-ms microphone block wholly after the boundary.
            device.callback(bytes(4410), 2205, None, False)
            return consumed.get(timeout=2)

        with (
            closing(VoiceSession(vocabulary="hybrid", echo_suppression=False)) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", side_effect=recognize),
            patch("voice.draft_verifier.DraftVerifier"),
            patch.object(voice, "_consume", side_effect=consume),
        ):
            voice.set_hands_free(True)
            voice.start(consent=True)
            capture = voice._capture
            try:
                self.assertEqual(voice.events.get(timeout=2).kind, "ready")
                idle, _, first = frame()
                voice.arm(threading.Event())
                grammar, revision, second = frame()
                self.assertTrue(preparing.wait(2))
                self.assertIsNot(grammar, revision)
                self.assertIs(revision, new_open[1])
                self.assertIsNot(revision, idle)
                self.assertGreater(second, first)
                release.set()
                device.callback(bytes(4410), 2205, None, True)
                _, after_gap, third = frame()
                self.assertIs(after_gap, new_open[2])
                self.assertIsNot(after_gap, revision)
                self.assertGreater(third, second)
            finally:
                release.set()
                voice.disable_input()
                capture.join(2)
