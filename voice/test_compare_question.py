"""Check diagnostic outcomes, runtime isolation, consent and cancellation."""

import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from .compare_question import compare


class CompareQuestionTests(unittest.TestCase):
    def setUp(self):
        self.event = threading.Event()
        self.params = SimpleNamespace(audio_ctx=384)
        self.model = Mock(_params=self.params)
        self.engine = SimpleNamespace(_whisper=self.model, _lock=threading.Lock())
        self.clip = (np.arange(8000, dtype="<i2").tobytes(), 16000)
        self.seen = []
        self.text = "Where is the receipt?"
        self.score = 0.91

        def native(samples, **options):
            self.assertTrue(self.engine._lock.locked())
            self.assertEqual(set(options) - {"extract_probability", "audio_ctx"}, set())
            if "audio_ctx" in options:
                self.params.audio_ctx = options["audio_ctx"]
            self.seen.append((len(samples), self.params.audio_ctx))
            return [SimpleNamespace(text=self.text, probability=self.score)]

        self.model.transcribe.side_effect = native

    def run_comparison(self, clips=None, **options):
        clips = [self.clip] if clips is None else clips
        return compare(
            self.engine,
            clips,
            ["Where is the receipt?"] * len(clips),
            cancelled=self.event,
            **options,
        )

    def test_signal_variations_context_and_redacted_report(self):
        report = self.run_comparison([self.clip, None])
        self.assertEqual(set(report), {"variants"})
        self.assertEqual(
            self.seen,
            [(8000, 384), (16000, 384), (8889, 384), (8000, 768), (7273, 384)],
        )
        for rows in report["variants"].values():
            self.assertTrue(rows[0]["exact"])
            self.assertEqual(rows[0]["disposition"], "accepted")
            self.assertEqual(rows[1]["disposition"], "no_clip")
            self.assertIsNone(rows[1]["exact"])
            self.assertIsNotNone(rows[0]["elapsed_ms"])
        self.assertNotIn("receipt", json.dumps(report, allow_nan=False))

    def test_truthy_non_boolean_does_not_authorize_words(self):
        self.assertNotIn("words", self.run_comparison(show_words="false"))

    def test_words_opt_in_and_live_review_decisions(self):
        for text, score, expected in (
            ("Where is the receipt?", 0.79, "reviewed"),
            ("Which receipt is not here?", 0.99, "reviewed"),
            ("Please open the receipt.", 0.98, "rejected"),
            ("Where is the receipt then click it?", 0.98, "rejected"),
            ("", float("nan"), "rejected"),
        ):
            with self.subTest(text=text):
                self.text, self.score = text, score
                report = self.run_comparison(show_words=True)
                row = report["variants"]["stock"][0]
                self.assertEqual(row["disposition"], expected)
                self.assertEqual(report["words"]["stock"], [text.lower().rstrip("?.")])
                json.dumps(report, allow_nan=False)

    def test_context_restored_and_error_private_when_native_fails(self):
        original = self.model.transcribe.side_effect

        def failing(samples, **options):
            segments = original(samples, **options)
            if "audio_ctx" in options:
                raise RuntimeError("private utterance in native error")
            return segments

        self.model.transcribe.side_effect = failing
        report = self.run_comparison()
        self.assertEqual(report["variants"]["context_768"][0]["disposition"], "error")
        self.assertNotIn("private utterance", json.dumps(report))
        self.assertEqual(self.params.audio_ctx, 384)
        self.assertEqual(self.seen[-1][1], 384)
        self.assertFalse(self.engine._lock.locked())

    def test_cancelled_inference_discards_its_words_and_skips_later_calls(self):
        original = self.model.transcribe.side_effect

        def cancel(samples, **options):
            segments = original(samples, **options)
            self.event.set()
            return segments

        self.model.transcribe.side_effect = cancel
        report = self.run_comparison([self.clip, self.clip], show_words=True)
        self.assertEqual(len(self.seen), 1)
        for name, rows in report["variants"].items():
            self.assertEqual(report["words"][name], [None, None])
            self.assertTrue(all(r["disposition"] == "cancelled" for r in rows))

    def test_locked_model_and_invalid_audio_skip_decoding(self):
        with self.engine._lock:
            result = self.run_comparison([self.clip, (b"odd", 16000)])
        for rows in result["variants"].values():
            self.assertEqual([r["disposition"] for r in rows], ["busy", "no_clip"])
        self.model.transcribe.assert_not_called()
