"""Inject command decoder stalls behind a paced 16 kHz microphone callback."""

import os
import queue
import sys
import threading
import time
import unittest
import wave
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .session import VoiceSession
from .speech import _Playback

SAMPLES = 800
QUESTION = "where is the menu"


def numbered(number):
    return number.to_bytes(2, "little") * SAMPLES


class BurstCaptureTests(unittest.TestCase):
    @contextmanager
    def session(self, *, direct=True, native=False, stall_at=2, ready_on=None):
        # The optional question decoder stands in for a native transcription.
        # The command path can use the installed, unmodified Vosk recognizer.
        entered = threading.Event()
        release = threading.Event()
        question_ready = threading.Event()
        command_blocks = []
        question_blocks = []
        processed = queue.Queue()
        device = Mock()
        device.query_devices.return_value = {"default_samplerate": 16000}

        @contextmanager
        def stream(*, callback, **kwargs):
            device.callback = callback
            yield SimpleNamespace(active=True)

        device.RawInputStream.side_effect = stream

        def question_feed(pcm):
            question_blocks.append(pcm)
            if pcm == ready_on:
                question_ready.wait(3)
                return QUESTION

        with ExitStack() as stack:
            voice = stack.enter_context(
                closing(
                    VoiceSession(
                        os.environ.get("GLIDE_VOSK_MODEL"),
                        vocabulary="hybrid",
                        diagnostics=True,
                        echo_suppression=False,
                        review_questions=True,
                        question_model="test-model",
                        direct_questions=direct,
                    )
                )
            )
            voice._question_verifier = Mock()
            factory = voice._recognizer

            def recognize(rate, *, armed):
                if native:
                    reader = factory(rate, armed=armed)
                else:
                    reader = Mock()
                    reader.PartialResult.return_value = '{"partial":""}'
                    reader.AcceptWaveform.return_value = False
                accept = reader.AcceptWaveform

                def accept_with_stall(block):
                    command_blocks.append((voice._generation, block))
                    if len(command_blocks) == stall_at:
                        entered.set()
                        release.wait(4)
                    return accept(block)

                wrapped = Mock(wraps=reader)
                wrapped.AcceptWaveform.side_effect = accept_with_stall
                return wrapped

            consume = voice._consume

            def observe(*args, **kwargs):
                result = consume(*args, **kwargs)
                processed.put(args[3])
                return result

            stack.enter_context(patch.dict(sys.modules, sounddevice=device))
            stack.enter_context(
                patch.object(voice, "_recognizer", side_effect=recognize)
            )
            stack.enter_context(patch.object(voice, "_consume", side_effect=observe))
            path = (
                "voice.direct_question.DirectQuestion"
                if direct
                else "voice.followup.Followup"
            )
            decoder = stack.enter_context(patch(path)).return_value
            decoder.feed.side_effect = question_feed
            decoder.expired = False
            activity = stack.enter_context(patch("voice.activity.SpeechActivity"))
            activity.return_value.feed.return_value = True
            activity.return_value.onset_ms = 50
            voice.set_yield_on_voice(True, followups=True)
            target = threading.Event()
            voice.arm(target)
            voice.start(consent=True)
            try:
                self.assertEqual(voice.events.get(timeout=8).kind, "ready")
                at = time.perf_counter()
                voice._speech._playback = _Playback(
                    -16, None, dac_window=(at - 1, at + 8)
                )
                time.sleep(0.055)

                def feed(block, status=False):
                    device.callback(block, SAMPLES, None, status)

                yield SimpleNamespace(
                    voice=voice,
                    feed=feed,
                    entered=entered,
                    release=release,
                    question_ready=question_ready,
                    command_blocks=command_blocks,
                    question_blocks=question_blocks,
                    target=target,
                    processed=processed,
                )
            finally:
                release.set()
                question_ready.set()
                voice.disable_input()
                self.assertTrue(voice.wait_for_input_stop(5))

    def inject_paced_stall(self, capture, frames):
        self.assertTrue(capture.entered.wait(2))
        # Submit 22 contiguous 50 ms frames while AcceptWaveform is busy.
        at = time.perf_counter()
        for i, frame in enumerate(frames, start=1):
            time.sleep(max(0, at + i * 0.05 - time.perf_counter()))
            capture.feed(frame)
        capture.release.set()

    def test_comparison_at_1100_ms(self):
        for direct in (False, True):
            with (
                self.subTest(direct=direct),
                self.session(
                    direct=direct,
                    native=bool(os.environ.get("GLIDE_VOSK_MODEL")),
                    ready_on=numbered(24),
                ) as c,
            ):
                c.feed(numbered(1))
                self.assertEqual(c.voice.events.get(timeout=2).kind, "yield")
                c.feed(numbered(2))
                c.question_ready.set()
                self.inject_paced_stall(c, (numbered(i) for i in range(3, 25)))
                while c.processed.get(timeout=2) != numbered(24):
                    pass
                d = c.voice.diagnostics()
                self.assertGreaterEqual(d.max_commands_ms, 1080)
                self.assertEqual(d.queue_full_gaps, 0 if direct else 1)
                if direct:
                    self.assertEqual(c.voice.events.get(timeout=2).text, QUESTION)
                    all_blocks = [numbered(i) for i in range(1, 25)]
                    self.assertEqual(c.question_blocks, all_blocks)
                    self.assertEqual(
                        [block for _, block in c.command_blocks], all_blocks
                    )
                else:
                    self.assertTrue(c.voice.events.empty())
                    self.assertNotIn(numbered(24), c.question_blocks)

    def test_replacing_the_turn_discards_the_burst_and_restores_16_frame_limit(self):
        with self.session(ready_on=numbered(1)) as c:
            c.feed(numbered(1))
            self.assertEqual(c.voice.events.get(timeout=2).kind, "yield")
            c.feed(numbered(2))
            self.assertTrue(c.entered.wait(2))
            for i in range(22):
                c.feed(numbered(3 + i))
            new_target = threading.Event()
            c.voice.arm(new_target)
            time.sleep(0.055)
            for i in range(16):
                c.feed(numbered(25 + i))
            self.assertEqual(c.voice.diagnostics().queue_full_gaps, 0)
            c.feed(numbered(41))
            self.assertEqual(c.voice.diagnostics().queue_full_gaps, 1)
            c.question_ready.set()
            c.release.set()
            self.assertEqual(
                [c.processed.get(timeout=2) for _ in range(2)],
                [numbered(1), numbered(2)],
            )
            self.assertFalse(new_target.is_set())
            self.assertTrue(c.voice.events.empty())

    def test_device_gap_revokes_ready_result_and_discards_all_older_audio(self):
        with self.session(ready_on=numbered(1)) as c:
            c.feed(numbered(1))
            self.assertEqual(c.voice.events.get(timeout=2).kind, "yield")
            c.feed(numbered(2))
            self.assertTrue(c.entered.wait(2))
            for i in range(3, 25):
                c.feed(numbered(i))
            generation = c.voice._generation
            c.question_ready.set()
            c.voice._followup_worker.thread.join(2)
            c.feed(numbered(25), SimpleNamespace(input_overflow=True))
            time.sleep(0.055)  # Post-gap samples must lie wholly after the boundary.
            c.feed(numbered(26))
            c.release.set()
            while c.processed.get(timeout=2) != numbered(26):
                pass
            self.assertEqual(
                c.command_blocks,
                [
                    (generation, numbered(1)),
                    (generation, numbered(2)),
                    (generation + 1, numbered(26)),
                ],
            )
            self.assertEqual(c.voice.diagnostics().device_overflow_gaps, 1)
            self.assertFalse(c.target.is_set())
            self.assertTrue(c.voice.events.empty())

    def test_burst_buffer_is_finite_and_revokes_the_question_on_overflow(self):
        with self.session(ready_on=numbered(1)) as c:
            c.feed(numbered(1))
            self.assertEqual(c.voice.events.get(timeout=2).kind, "yield")
            c.feed(numbered(2))
            self.assertTrue(c.entered.wait(2))
            for i in range(28):
                c.feed(numbered(i + 3))
            self.assertEqual(c.voice.diagnostics().queue_full_gaps, 0)
            c.feed(numbered(31))
            self.assertEqual(c.voice.diagnostics().queue_full_gaps, 1)
            c.question_ready.set()
            c.release.set()
            self.assertEqual(
                [c.processed.get(timeout=2) for _ in range(2)],
                [numbered(1), numbered(2)],
            )
            self.assertTrue(c.voice.events.empty())

    @unittest.skipUnless(
        os.environ.get("GLIDE_VOSK_MODEL"), "requires local Vosk model"
    )
    def test_native_stop_in_backlog_wins_over_completed_question(self):
        path = Path(__file__).with_name("fixtures") / "stop.wav"
        with wave.open(str(path)) as wav:
            frames = [block for block in iter(lambda: wav.readframes(SAMPLES), b"")]
        with self.session(native=True, stall_at=14, ready_on=frames[0]) as c:
            c.feed(frames[0])
            self.assertEqual(c.voice.events.get(timeout=2).kind, "yield")
            for frame in frames[1:14]:
                c.feed(frame)
                time.sleep(0.05)
            self.assertTrue(c.entered.wait(2))
            c.question_ready.set()
            c.voice._followup_worker.thread.join(1)
            self.assertEqual(c.voice._followup_worker.advance(), (True, QUESTION))
            self.inject_paced_stall(c, frames[14:36])
            self.assertTrue(c.target.wait(2))
            self.assertEqual(c.voice.events.get(timeout=1).kind, "stop")
            self.assertEqual(c.voice.diagnostics().queue_full_gaps, 0)
            self.assertTrue(c.voice.events.empty())
