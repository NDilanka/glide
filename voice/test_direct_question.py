"""Bounded offline endpoint capture and descriptive-question decisions."""

import unittest
from unittest.mock import Mock

import numpy as np

from .direct_question import DirectQuestion


def speech(rate=16000, amplitude=1000):
    t = np.arange(rate // 20) / rate
    return (amplitude * np.sin(2 * np.pi * 200 * t)).astype("<i2").tobytes()


class DirectQuestionTests(unittest.TestCase):
    def decode(self, heard, *, rate=16000, strict=False, score=0.95):
        verifier = Mock()
        verifier.transcribe.return_value = (heard, score)
        probe = Mock()
        decoder = DirectQuestion(
            None, rate, verifier, probe=probe, strict_review=strict
        )
        voiced = speech(rate)
        quiet = bytes(len(voiced))
        for block in [quiet] * 5 + [voiced] * 10 + [quiet] * 11:
            self.assertIsNone(decoder.feed(block))
            self.assertFalse(decoder.expired)
        answer = decoder.feed(quiet)
        self.assertTrue(decoder.expired)
        self.assertIsNone(decoder.feed(quiet))
        verifier.transcribe.assert_called_once()
        probe.assert_called_once_with({}, heard)
        return answer, decoder.suggestion, verifier.transcribe.call_args.args

    def test_descriptive_question_keeps_preroll_and_raises_quiet_mic_level(self):
        question = "which window shows the address"
        for rate in (16000, 44100, 48000):
            with self.subTest(rate=rate):
                answer, suggestion, (pcm, actual_rate) = self.decode(
                    question, rate=rate
                )
                self.assertEqual(answer, question)
                self.assertIsNone(suggestion)
                samples = np.frombuffer(pcm, dtype="<i2")
                self.assertEqual(actual_rate, rate)
                self.assertEqual(len(samples), 19 * (rate // 20))
                self.assertFalse(samples[: 5 * (rate // 20)].any())
                self.assertGreater(np.abs(samples).max(), 5000)

    def test_controls_and_missing_transcript(self):
        for heard in (
            "stop",
            "glide stop",
            "please turn on the camera",
            "can you open the settings",
            "what time is it then click settings",
            "where is the envelope and send the reply",
            "she asked where is the envelope",
            "the window is open",
            "",
        ):
            with self.subTest(heard=heard):
                self.assertEqual(self.decode(heard)[:2], (None, None))

    def test_unscored_or_unreliable_words_require_review(self):
        question = "where is the outline"
        for score in (None, float("nan"), 0.79, 1.2):
            self.assertEqual(self.decode(question, score=score)[:2], (None, question))

    def test_negation_and_strict_mode_require_review(self):
        question = "where is the folder"
        negated = "which invoices have not been paid"
        self.assertEqual(self.decode(negated)[:2], (None, negated))
        self.assertEqual(self.decode(question, strict=True)[:2], (None, question))

    def test_overlong_speech_does_not_decode_a_prefix_and_reset_starts_clean(self):
        verifier = Mock()
        verifier.transcribe.return_value = ("where is the clock", 0.95)
        decoder = DirectQuestion(None, 16000, verifier)
        voiced = speech()
        quiet = bytes(len(voiced))
        for block in [voiced] * 81 + [quiet] * 12:
            self.assertIsNone(decoder.feed(block))
        self.assertTrue(decoder.expired)
        verifier.transcribe.assert_not_called()
        decoder.reset()
        for block in [voiced] * 5 + [quiet] * 11:
            self.assertIsNone(decoder.feed(block))
        self.assertEqual(decoder.feed(quiet), "where is the clock")

    def test_short_pause_does_not_cut_off_the_end_of_a_question(self):
        verifier = Mock()
        verifier.transcribe.return_value = ("can you read the label", 0.95)
        decoder = DirectQuestion(None, 16000, verifier)
        voiced = speech()
        quiet = bytes(len(voiced))
        for block in [voiced] * 8 + [quiet] * 9 + [voiced] * 10 + [quiet] * 11:
            self.assertIsNone(decoder.feed(block))
        self.assertEqual(decoder.feed(quiet), "can you read the label")
        self.assertEqual(len(verifier.transcribe.call_args.args[0]), 31 * len(voiced))

    def test_steady_room_noise_ends_a_question_but_fluctuating_speech_does_not(self):
        verifier = Mock()
        verifier.transcribe.return_value = ("where is the clock", 0.95)
        decoder = DirectQuestion(None, 16000, verifier)
        voiced = speech(amplitude=1800)
        room = speech(amplitude=150)
        soft = speech(amplitude=330)
        for block in [voiced] * 5 + [room, soft] * 10 + [room] * 11:
            self.assertIsNone(decoder.feed(block))
            self.assertFalse(decoder.expired)
        self.assertEqual(decoder.feed(room), "where is the clock")
        verifier.transcribe.assert_called_once()
        self.assertEqual(len(verifier.transcribe.call_args.args[0]), 29 * len(room))

    def test_quiet_impulse_and_malformed_frame_abstain(self):
        voiced = speech()
        quiet = bytes(len(voiced))
        for blocks in ([quiet] * 161, [voiced] + [quiet] * 12, [quiet[:-1]]):
            verifier = Mock()
            decoder = DirectQuestion(None, 16000, verifier)
            for block in blocks:
                self.assertIsNone(decoder.feed(block))
            self.assertTrue(decoder.expired)
            verifier.transcribe.assert_not_called()
