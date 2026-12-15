"""The completed frame identifies which part of the input loop stalled."""

import sys
import threading
import time
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession, _StopCandidate


class CaptureStageCostsTests(unittest.TestCase):
    def test_stage_peaks_are_measured_and_reset_on_the_next_turn(self):
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}

        @contextmanager
        def stream(**options):
            device.callback = options["callback"]
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        now = 100.0

        def cost(delay, value):
            def run(*args, **kwargs):
                nonlocal now
                now += delay
                return value

            return run

        with (
            patch("voice.session.time", SimpleNamespace(perf_counter=lambda: now)),
            closing(VoiceSession(vocabulary="hybrid", diagnostics=True)) as voice,
            patch.dict(sys.modules, sounddevice=device),
            patch.object(voice, "_recognizer", return_value=Mock()),
            patch.object(
                voice, "_candidate", side_effect=cost(0.120, _StopCandidate())
            ),
            patch("voice.session.EchoSuppressor") as suppressor,
            patch.object(voice, "_consume_commands", side_effect=cost(0.280, None)),
            patch.object(voice, "_conversation", side_effect=cost(0.040, None)),
        ):
            pcm = bytes(1600)
            suppressor.return_value.filter.side_effect = cost(0.080, pcm)
            voice.set_yield_on_voice(True)
            voice.start(consent=True)
            try:
                self.assertEqual(voice.events.get(timeout=2).kind, "ready")
                voice.arm(threading.Event())
                now += 0.060
                device.callback(pcm, 800, None, False)
                deadline = time.monotonic() + 2
                while not (obs := voice.diagnostics()).max_worker_ms:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.001)
                self.assertEqual(
                    (
                        obs.max_generation_setup_ms,
                        obs.max_echo_ms,
                        obs.max_commands_ms,
                        obs.max_conversation_ms,
                        obs.max_worker_ms,
                    ),
                    (120, 80, 280, 40, 520),
                )
                voice.disarm()
                self.assertEqual(voice.diagnostics().max_commands_ms, 0)
            finally:
                voice.disable_input()
                self.assertTrue(voice.wait_for_input_stop(2))
