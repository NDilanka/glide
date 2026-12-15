"""A stalled optional decoder never delays Stop or starts from a speech suffix."""

import json
import queue
import sys
import threading
import time
import unittest
from concurrent.futures import Future
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession


class LateRevisionDecoderTests(unittest.TestCase):
    @contextmanager
    def capture(self):
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}

        @contextmanager
        def stream(**options):
            device.callback = options["callback"]
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        spare = Future()
        observed = queue.Queue()
        quiet = bytes(1600)
        stop_pcm = bytes([39, 4]) * 800

        def recognize(rate, *, armed):
            decoder = Mock()
            decoder.PartialResult.return_value = '{"partial":""}'
            decoder.AcceptWaveform.side_effect = lambda block: (
                armed and block == stop_pcm
            )
            decoder.Result.return_value = json.dumps(
                {
                    "text": "glide stop",
                    "result": [
                        {"word": "glide", "conf": 1},
                        {"word": "stop", "conf": 1},
                    ],
                }
            )
            return decoder

        with (
            closing(VoiceSession(vocabulary="hybrid", echo_suppression=False)) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", side_effect=recognize),
            patch.object(voice, "_prepare_decoder", side_effect=[spare, Future()]),
            patch("voice.draft_verifier.DraftVerifier"),
        ):
            original = voice._consume

            def consume(recognizer, candidate, *args, **kwargs):
                original(recognizer, candidate, *args, **kwargs)
                observed.put(candidate)

            def frame(pcm):
                device.callback(pcm, 800, None, False)
                return observed.get(timeout=1)

            with patch.object(voice, "_consume", side_effect=consume):
                voice.set_hands_free(True)
                voice.start(consent=True)
                try:
                    self.assertEqual(voice.events.get(timeout=2).kind, "ready")
                    target = threading.Event()
                    voice.arm(target)
                    time.sleep(0.065)
                    frame(quiet)  # Consume the already-prepared decoder.
                    device.callback(quiet, 800, None, True)
                    time.sleep(0.065)
                    yield voice, frame, spare, target, quiet, stop_pcm
                finally:
                    voice.disable_input()
                    self.assertTrue(voice.wait_for_input_stop(2))

    def test_stop_after_gap_proceeds_before_revision_decoder_is_available(self):
        with self.capture() as (voice, frame, spare, target, _, stop_pcm):
            candidate = frame(stop_pcm)
            self.assertFalse(spare.done())
            self.assertIsNone(candidate.revision)
            self.assertTrue(target.is_set())
            self.assertEqual(voice.events.get(timeout=1).kind, "stop")

    def test_revision_waits_for_fresh_quiet_after_decoder_becomes_available(self):
        with self.capture() as (_, frame, spare, _, quiet, _):
            for _ in range(8):
                candidate = frame(quiet)
            self.assertIsNone(candidate.revision)
            self.assertTrue(candidate.draft_ready)
            late = Mock()
            late.AcceptWaveform.return_value = False
            spare.set_result(late)
            candidate = frame(bytes([15, 6]) * 800)
            self.assertIs(candidate.revision, late)
            for _ in range(6):
                frame(quiet)
            late.AcceptWaveform.assert_not_called()
            frame(quiet)
            late.AcceptWaveform.assert_called_once_with(quiet)
