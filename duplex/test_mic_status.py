"""Only the current microphone can update room controls."""

import sys
import threading
import unittest
from contextlib import closing, contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from voice.session import VoiceEvent

from .session import DuplexSession


class MicrophoneStatusTests(unittest.TestCase):
    def test_restart_filters_old_status_in_both_queues_and_tags_new_status(self):
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}

        @contextmanager
        def stream(**options):
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        with closing(DuplexSession()) as session:
            failure, ready, drained = (threading.Event() for _ in range(3))
            original_event = session._event

            def observe(kind, *args, **kwargs):
                original_event(kind, *args, **kwargs)
                if kind == "error" and kwargs.get("mic_epoch") == 2:
                    failure.set()
                if kind == "ready" and kwargs.get("mic_epoch") == 7:
                    ready.set()
                if kind == "error" and not kwargs:
                    drained.set()

            with (
                patch.dict(sys.modules, sounddevice=device),
                patch.object(session, "_event", side_effect=observe),
                patch.object(session.voice, "_candidate", return_value=Mock()),
                patch.object(
                    session.voice,
                    "_recognizer",
                    side_effect=[OSError("device unavailable"), Mock(), Mock()],
                ),
            ):
                session.enable_microphone(consent=True, mic_epoch=2)
                try:
                    self.assertTrue(failure.wait(2))
                    session.disable_microphone(mic_epoch=4)
                    self.assertTrue(session.voice.wait_for_input_stop(2))
                    session.enable_microphone(consent=True, mic_epoch=7)
                    self.assertTrue(ready.wait(2))
                    # Also deliver status that hadn't reached the room queue
                    # before the change. A speech error marks the end of this batch.
                    for kind in ("error", "ready"):
                        session.voice.events.put(VoiceEvent(kind, mic_epoch=2))
                    session.voice.events.put(VoiceEvent("speech_error"))
                    self.assertTrue(drained.wait(2))
                    self.assertEqual(
                        [(e.kind, e.mic_epoch) for e in session.poll()],
                        [("ready", 7), ("error", None)],
                    )
                finally:
                    session.disable_microphone()
                    self.assertTrue(session.voice.wait_for_input_stop(2))
