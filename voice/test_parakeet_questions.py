"""Fast checks for the synthetic, unscored direct-question comparison."""

import importlib.util
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch


@unittest.skipUnless(
    importlib.util.find_spec("numpy"), "Synthetic capture requires NumPy"
)
class ParakeetQuestionReplayTests(unittest.TestCase):
    def test_unscored_endpoint_requires_review_and_preserves_command_veto(self):
        import numpy as np

        from .bench_questions import Trial
        from .check_parakeet_questions import UnscoredParakeet, evaluate_row, summarize

        rate = 16000
        rng = np.random.default_rng(22)
        voiced = rng.integers(-4000, 4001, rate, dtype=np.int16).astype("<i2").tobytes()
        audio = bytes(rate // 2) + voiced + bytes(rate * 4)

        class Engine:
            words = "Where is the menu?"

            def transcribe(self, pcm):
                self.last = pcm
                return self.words

        engine = Engine()
        wrapped = UnscoredParakeet(engine)
        rows = []
        for category, words in (
            ("question", "where is the menu"),
            ("command", "can you open the settings"),
        ):
            trial = Trial(category, "holdout", category, "synthetic", words)
            engine.words = words.capitalize() + "?"
            frame_bytes = rate // 20 * 2
            blocks = [
                audio[i : i + frame_bytes] for i in range(0, len(audio), frame_bytes)
            ]
            with patch(
                "voice.bench_questions.captured_blocks", return_value=(1, (), blocks)
            ):
                row = evaluate_row(wrapped, trial, audio, rate, whole=True)
            self.assertFalse(row["result"]["transcript"])
            self.assertEqual(row["endpoint"]["words"], words)
            self.assertEqual(row["whole_clip"]["words"], words)
            self.assertEqual(len(engine.last), round(len(audio) / 2 * 24000 / rate) * 2)
            self.assertEqual(
                row["result"].get("suggestion"),
                words if category == "question" else None,
            )
            rows.append(row)
        self.assertEqual(summarize(rows)["controls"]["trials"], 1)
        self.assertEqual(summarize(rows)["questions"]["manual_review"], {"exact": 1})

    def test_absent_endpoint_is_not_an_exact_silent_transcript(self):
        from .check_parakeet_questions import summarize

        sample = {
            "suite": "holdout",
            "expected": None,
            "phrase": "",
            "category": "silence",
            "onset_audio_ms": None,
            "endpoint": None,
            "result": {"automatic": "rejected", "manual_review": "none"},
        }
        self.assertEqual(
            summarize([sample])["controls"]["endpoint"], {"not_decoded": 1}
        )


class ParakeetSummaryTests(unittest.TestCase):
    def setUp(self):
        from duplex.parakeet import _ASSETS

        from .question_verifier import PARAKEET_ID

        def trial(suite, question, draft, automatic, digest):
            secret = "private synthetic wording"
            return {
                "suite": suite,
                "phrase": secret,
                "expected": secret if question else None,
                "pcm_sha256": digest * 64,
                "endpoint": {"words": secret},
                "onset_audio_ms": 500,
                "result": {
                    "automatic": automatic,
                    "manual_review": draft,
                    "transcript": secret,
                    "suggestion": secret,
                },
            }

        def cohort(rate, rows):
            return {
                "sample_rate": rate,
                "trials": rows,
                "summary": "private stale summary",
            }

        self.report = {
            "synthetic": True,
            "paced": False,
            "score": None,
            "engine": PARAKEET_ID,
            "model_sha256": dict(_ASSETS),
            "path": "/private/path",
            "cohorts": {
                "frozen16": cohort(
                    16000,
                    [
                        trial("original", True, "exact", "exact", "1"),
                        trial("holdout", True, "wrong", "accepted_wrong", "2"),
                        trial("holdout", False, "offered", "false_accept", "3"),
                    ],
                ),
                "generalization44": cohort(
                    44100, [trial("generalization", True, "none", "rejected", "4")]
                ),
                "noise44": cohort(
                    44100, [trial("noise", True, "none", "rejected", "5")]
                ),
            },
        }

    def test_default_live_and_saved_report_share_private_summary(self):
        from .check_parakeet_questions import main, summary_report

        expected = summary_report(self.report)
        groups = expected["cohorts"]["frozen16"]["groups"]
        self.assertEqual(groups["holdout_questions"]["manual_review"]["wrong"], 1)
        self.assertEqual(groups["holdout_questions"]["automatic"]["accepted_wrong"], 1)
        self.assertEqual(groups["original_questions"]["automatic"]["exact"], 1)
        self.assertEqual(groups["controls"]["manual_review"]["offered"], 1)
        self.assertEqual(groups["controls"]["automatic"]["false_accept"], 1)
        noisy = expected["cohorts"]["noise44"]["groups"]["questions"]
        self.assertEqual(noisy["manual_review"]["none"], 1)
        self.assertNotIn("whole_clip", noisy)
        self.assertNotIn("sherpa_onnx_version", expected)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.json"
            path.write_text(json.dumps(self.report), encoding="utf-8")
            with patch(
                "voice.check_parakeet_questions.run", return_value=self.report
            ) as run:
                for argv in (
                    ["--model", "local", "--fixtures", "zip"],
                    ["--summary", "--from-report", str(path)],
                ):
                    with (
                        self.subTest(argv=argv),
                        redirect_stdout(io.StringIO()) as stdout,
                    ):
                        main(argv)
                    self.assertNotIn("private", stdout.getvalue())
                    self.assertEqual(json.loads(stdout.getvalue()), expected)
                run.assert_called_once()

    def test_reordering_pcm_changes_fingerprint_and_unknown_fields_do_not_leak(self):
        from .check_parakeet_questions import summary_report

        first = summary_report(self.report)["cohorts"]["frozen16"]
        rows = self.report["cohorts"]["frozen16"]["trials"]
        rows.reverse()
        second = summary_report(self.report)["cohorts"]["frozen16"]
        self.assertEqual(first["groups"], second["groups"])
        self.assertNotEqual(
            first["ordered_pcm_hashes_sha256"], second["ordered_pcm_hashes_sha256"]
        )
        rows[0]["result"]["automatic"] = "private invalid outcome"
        with self.assertRaisesRegex(ValueError, "^Unrecognized outcome category"):
            summary_report(self.report)


class ParakeetQuestionModeTests(unittest.TestCase):
    def test_layout_disambiguates_direct_only_from_legacy_models(self):
        from .question_verifier import (
            QuestionVerifier,
            direct_question_verifier,
            is_parakeet_directory,
        )

        with TemporaryDirectory() as d:
            root = Path(d)
            with patch("voice.question_verifier.QuestionVerifier") as ordinary:
                self.assertIs(direct_question_verifier(root), ordinary.return_value)
                model = root / "base.bin"
                model.write_bytes(b"file")
                self.assertIs(direct_question_verifier(model), ordinary.return_value)
            (root / "encoder.int8.onnx").write_bytes(b"partial")
            self.assertTrue(is_parakeet_directory(root))
            with self.assertRaisesRegex(ValueError, "require --direct-questions"):
                QuestionVerifier(root)
            with self.assertRaises(FileNotFoundError):
                direct_question_verifier(root)
            (root / "encoder-epoch-99-avg-1.int8.onnx").touch()
            with self.assertRaisesRegex(ValueError, "only one"):
                direct_question_verifier(root)

    @unittest.skipUnless(
        importlib.util.find_spec("numpy"), "Rate adaptation requires NumPy"
    )
    def test_actual_adapter_matches_measured_pcm_and_never_supplies_a_score(self):
        import numpy as np

        from .challenge import _pcm, _resample
        from .direct_question import DirectQuestion
        from .question_verifier import direct_question_verifier

        with TemporaryDirectory() as d, patch("duplex.parakeet.Parakeet") as backend:
            folder = Path(d)
            (folder / "decoder.int8.onnx").touch()
            verifier = direct_question_verifier(folder)
            backend.return_value.transcribe.return_value = "Where is the Menu?"
            for rate in (8000, 16000, 24000, 44100, 48000, 192000):
                audio = np.arange(rate, dtype="<i2")
                self.assertEqual(
                    verifier.transcribe(audio.tobytes(), rate),
                    ("where is the menu", None),
                )
                expected = _pcm(_resample(audio, rate, 24000)).tobytes()
                backend.return_value.transcribe.assert_called_with(expected)
            for data, rate in (
                (b"", 24000),
                (b"abc", 16000),
                (bytes(10000), 900),
                (bytes(400000), 24000),
            ):
                self.assertEqual(verifier.transcribe(data, rate), ("", None))
            with verifier._lock:
                self.assertEqual(verifier.transcribe(bytes(48000), 24000), ("", None))
            self.assertEqual(backend.return_value.transcribe.call_count, 6)
            # A future upstream score cannot turn a draft into an automatic question.
            decoder = DirectQuestion(None, 16000, verifier)
            decoder._audio = bytearray(np.arange(16000, dtype="<i2").tobytes())
            decoder._voiced = 20
            with patch.object(
                verifier, "transcribe", return_value=("where is the menu", 1.0)
            ):
                self.assertIsNone(decoder._finish())
            self.assertEqual(decoder.suggestion, "where is the menu")

    def test_compare_questions_refuses_unscored_model_before_capture(self):
        from .question_mode import check_question_mode

        with TemporaryDirectory() as d:
            model = Path(d)
            (model / "joiner.int8.onnx").touch()
            parser = Mock()
            parser.error.side_effect = ValueError
            args = SimpleNamespace(
                question_model=model,
                cross_check=False,
                direct_questions=True,
                compare_questions=True,
            )
            with self.assertRaises(ValueError):
                check_question_mode(parser, args)
            parser.error.assert_called_once_with(
                "--compare-questions requires a local Whisper model."
            )
