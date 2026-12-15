import queue
import sys
import threading
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession


class CaptureRecoveryTest(unittest.TestCase):
    def test_device_rate_preference(self):
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 44100}
        device.PortAudioError = OSError
        with closing(VoiceSession()) as native:
            self.assertEqual(native._input_rate(device), 44100)
            device.check_input_settings.assert_not_called()
        with closing(VoiceSession(prefer_16khz=True)) as prefer:
            self.assertEqual(prefer._input_rate(device), 16000)
            device.check_input_settings.assert_called_once_with(
                channels=1, dtype="int16", samplerate=16000
            )
            device.check_input_settings.side_effect = OSError()
            self.assertEqual(prefer._input_rate(device), 44100)

    def test_gap_causes_and_recovery_during_worker_stall(self):
        rate = 44100
        frame = bytes(rate // 20 * 2)
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": rate}

        @contextmanager
        def stream(*, callback, **options):
            self.assertEqual(options["samplerate"], rate)
            device.callback = callback
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        now = 10.0
        clock = SimpleNamespace(perf_counter=lambda: now)
        entered, release = threading.Event(), threading.Event()
        observed = queue.Queue()
        with (
            closing(
                VoiceSession(
                    vocabulary="catalog", diagnostics=True, echo_suppression=False
                )
            ) as voice,
            patch.dict(sys.modules, {"sounddevice": device}),
            patch("voice.session.time", clock),
            patch.object(voice, "_recognizer", return_value=Mock()),
            patch.object(voice, "_candidate", return_value=Mock()),
        ):

            def consume(recognizer, candidate, generation, data, *args, **kwargs):
                if not entered.is_set():
                    entered.set()
                    release.wait(3)
                observed.put((generation, data))

            def feed(status=False):
                nonlocal now
                now += 0.051
                device.callback(frame, rate // 20, None, status)

            with patch.object(voice, "_consume", consume):
                voice.start(consent=True)
                worker = voice._capture
                try:
                    self.assertEqual(voice.events.get(timeout=3).kind, "ready")
                    feed(SimpleNamespace(input_overflow=True))
                    feed(True)
                    feed()
                    self.assertTrue(entered.wait(2))
                    for _ in range(17):
                        feed()
                    generation = voice._generation
                    for _ in range(5):
                        feed()
                    self.assertEqual(voice._generation, generation)
                    release.set()
                    self.assertLess(observed.get(timeout=2)[0], generation)
                    self.assertEqual(
                        [observed.get(timeout=2)[0] for _ in range(5)], [generation] * 5
                    )
                    d = voice.diagnostics()
                    self.assertEqual(
                        (
                            d.gaps,
                            d.device_overflow_gaps,
                            d.device_status_gaps,
                            d.queue_full_gaps,
                        ),
                        (3, 1, 1, 1),
                    )
                    self.assertEqual(d.input_rate_hz, rate)
                    self.assertGreaterEqual(d.max_worker_ms, 1000)
                finally:
                    release.set()
                    voice.disable_input()
                    worker.join(timeout=3)
