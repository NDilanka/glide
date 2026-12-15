"""Drive the output callback through an interruption with no hardware."""

import sys
import threading
import unittest
import wave
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .session import VoiceSession, _StopCandidate
from .speech import _play_pcm, _Playback


class PlaybackAbort(Exception):
    pass


class YieldTest(unittest.TestCase):
    def test_next_callback_after_activity(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.check_buffer(enabled)

    def check_buffer(self, enabled):
        with closing(VoiceSession(vocabulary="hybrid", review_questions=True)) as voice:
            voice.set_hands_free(True)
            target = threading.Event()
            voice.arm(target)
            voice.set_yield_on_voice(enabled)
            playback = voice._speech._playback = _Playback(-16, None)
            generation = voice._generation
            capture = threading.Event()
            candidate = _StopCandidate()
            recognizer = SimpleNamespace(
                AcceptWaveform=lambda _: False,
                PartialResult=lambda: '{"partial":""}',
            )
            block = b"\x00\x04" * 800
            timing = SimpleNamespace(outputBufferDacTime=1, currentTime=1)

            @contextmanager
            def output(*, callback, finished_callback, **kwargs):
                data = bytearray(len(block))
                with wave.open(
                    str(Path(__file__).with_name("fixtures") / "stop.wav")
                ) as audio:
                    audio.setpos(7200)
                    inputs = [audio.readframes(800) for _ in range(3 if enabled else 2)]
                for mic in inputs:
                    callback(data, 800, timing, None)
                    self.assertEqual(data, block)
                    voice._consume(recognizer, candidate, generation, mic, capture)
                if enabled:
                    with self.assertRaises(PlaybackAbort):
                        callback(data, 800, timing, None)
                    self.assertEqual(data, bytes(len(block)))
                else:
                    callback(data, 800, timing, None)
                    self.assertEqual(data, b"\x00\x01" * 800)
                finished_callback()
                yield

            device = SimpleNamespace(
                RawOutputStream=output, CallbackAbort=PlaybackAbort
            )
            with (
                patch.dict(sys.modules, sounddevice=device),
                patch("voice.speech.time.perf_counter", return_value=1),
                patch(
                    "voice.speech._pcm_for_device",
                    return_value=(block * 5, 16000, 1),
                ),
            ):
                _play_pcm(None, playback)
            self.assertEqual(playback.cancelled.is_set(), enabled)
            self.assertFalse(target.is_set())
            self.assertTrue(voice.events.empty())
