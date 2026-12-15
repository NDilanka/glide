"""Exercise bounded follow-up recognition under capture pressure."""

import os
import sys
import threading
import time
import unittest
import wave
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .followup_worker import FollowupWorker, ReviewSuggestion
from .session import VoiceSession, _StopCandidate
from .speech import _Playback


class FollowupWorkerTests(unittest.TestCase):
    def setUp(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.decoder = self.enterContext(patch("voice.followup.Followup"))
        self.decoder.return_value.feed.side_effect = self.slow_feed
        self.decoder.return_value.expired = False
        self.addCleanup(self.release.set)

    def slow_feed(self, block):
        self.started.set()
        self.release.wait(5)
        return "where is the menu"

    def test_optional_suggestion_is_typed_and_revocable(self):
        self.decoder.return_value.feed.side_effect = None
        self.decoder.return_value.feed.return_value = None
        self.decoder.return_value.expired = True
        self.decoder.return_value.suggestion = "where is the menu"
        worker = FollowupWorker(None, 16000, [bytes(1600)], time.monotonic() + 9)
        worker.thread.join(1)
        self.assertEqual(
            worker.advance(), (True, ReviewSuggestion("where is the menu"))
        )
        worker.cancel()
        self.assertEqual(worker.advance(), (True, None))

    def test_backlog_drops_whole_question_and_cannot_publish_late(self):
        worker = FollowupWorker(None, 16000, [bytes(1600)], time.monotonic() + 9)
        self.assertTrue(self.started.wait(1))
        for _ in range(worker.MAX_PENDING):
            self.assertEqual(worker.advance(bytes(1600)), (False, None))
        self.assertEqual(worker.advance(bytes(1600)), (True, None))
        self.release.set()
        worker.thread.join(1)
        self.assertEqual(worker.advance(), (True, None))
        self.decoder.return_value.feed.assert_called_once()

    def test_revoke_then_new_playback_while_decoder_is_stalled(self):
        with (
            closing(VoiceSession(vocabulary="hybrid", review_questions=True)) as voice,
            patch("voice.activity.SpeechActivity") as activity,
        ):
            activity.return_value.onset_ms = 50
            activity.return_value.feed.return_value = True
            target, capture = threading.Event(), threading.Event()
            voice.set_yield_on_voice(True, followups=True)
            voice.arm(target)

            def interrupt_reply():
                at = time.perf_counter()
                voice._speech._playback = _Playback(
                    -16, None, dac_window=(at - 1, at + 1)
                )
                candidate = _StopCandidate()
                voice._conversation(
                    candidate, voice._generation, target, capture, bytes(1600), None, at
                )
                self.assertEqual(voice.events.get_nowait().kind, "yield")
                return candidate

            original = interrupt_reply()
            self.assertTrue(self.started.wait(1))
            before = time.perf_counter()
            voice.disable_input()
            self.assertLess(time.perf_counter() - before, 0.25)
            # Simulate a fresh opt-in and another audible reply while the old
            # native call is still in progress. No second native decoder starts.
            interrupt_reply()
            self.assertEqual(voice.events.get_nowait().kind, "unheard")
            self.release.set()
            original.followup.thread.join(1)
            self.decoder.assert_called_once()
            self.assertTrue(voice.events.empty())

    def test_stop_endpoint_precedes_a_ready_followup_on_the_same_frame(self):
        with closing(VoiceSession(vocabulary="hybrid", review_questions=True)) as voice:
            target, capture = threading.Event(), threading.Event()
            voice.arm(target)
            voice.set_yield_on_voice(True, followups=True)
            candidate = _StopCandidate()
            self.release.set()
            worker = FollowupWorker(None, 16000, [bytes(1600)], time.monotonic() + 9)
            voice._followup_worker = candidate.followup = worker
            worker.thread.join(1)
            self.assertEqual(worker.advance(), (True, "where is the menu"))
            commands = Mock()
            commands.AcceptWaveform.return_value = True
            commands.Result.return_value = (
                '{"text":"glide stop","result":[{"word":"glide","conf":1},'
                '{"word":"stop","conf":1}]}'
            )
            voice._consume(commands, candidate, voice._generation, bytes(1600), capture)
            self.assertTrue(target.is_set())
            self.assertEqual(voice.events.get_nowait().kind, "stop")
            self.assertTrue(voice.events.empty())

    def test_idle_capture_delivers_result_without_another_audio_callback(self):
        self.exercise_capture(real_stop=False)

    @unittest.skipUnless(
        os.environ.get("GLIDE_VOSK_MODEL"), "requires local Vosk model"
    )
    def test_real_stop_during_stalled_followup(self):
        self.exercise_capture(real_stop=True)

    def exercise_capture(self, *, real_stop):
        rate = 16000
        block = bytes(rate // 20 * 2)
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": rate}

        @contextmanager
        def stream(*, callback, **kwargs):
            device.callback = callback
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream
        voice = self.enterContext(
            closing(
                VoiceSession(
                    os.environ.get("GLIDE_VOSK_MODEL"),
                    vocabulary="hybrid",
                    diagnostics=True,
                    echo_suppression=False,
                    review_questions=True,
                )
            )
        )
        self.enterContext(patch.dict(sys.modules, sounddevice=device))
        if not real_stop:
            commands = Mock()
            commands.AcceptWaveform.return_value = False
            commands.PartialResult.return_value = '{"partial": ""}'
            self.enterContext(patch.object(voice, "_recognizer", return_value=commands))
            self.enterContext(
                patch.object(voice, "_candidate", return_value=_StopCandidate())
            )
        activity = self.enterContext(patch("voice.activity.SpeechActivity"))
        activity.return_value.onset_ms = 50
        activity.return_value.feed.return_value = True
        voice.set_yield_on_voice(True, followups=True)
        target = threading.Event()
        voice.arm(target)
        voice.start(consent=True)
        capture = voice._capture
        try:
            self.assertEqual(voice.events.get(timeout=5).kind, "ready")
            at = time.perf_counter()
            voice._speech._playback = _Playback(-16, None, dac_window=(at - 1, at + 5))
            time.sleep(0.055)
            device.callback(block, rate // 20, None, False)
            self.assertTrue(self.started.wait(2))
            self.assertEqual(voice.events.get_nowait().kind, "yield")
            if not real_stop:
                self.release.set()
                self.assertEqual(voice.events.get(timeout=1).kind, "followup")
                return
            path = Path(__file__).with_name("fixtures") / "stop.wav"
            with wave.open(str(path)) as source:
                while data := source.readframes(rate // 20):
                    device.callback(data, len(data) // 2, None, False)
                    if target.wait(0.05):
                        break
            self.assertTrue(target.is_set())
            self.assertEqual(voice.events.get(timeout=1).kind, "stop")
            self.assertEqual(voice.diagnostics().gaps, 0)
            self.assertTrue(voice._followup_worker.thread.is_alive())
            self.release.set()
            voice._followup_worker.thread.join(1)
            self.assertTrue(voice.events.empty())
        finally:
            self.release.set()
            voice.disable_input()
            capture.join(2)
