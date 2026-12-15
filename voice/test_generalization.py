import unittest
from collections import Counter

from .bench_questions import SPEAKERS
from .bench_questions import corpus as benchmark_corpus
from .check_generalization import RATE, corpus, score, summarize


class GeneralizationTest(unittest.TestCase):
    def test_corpus_is_distinct_and_uses_each_voice_equally(self):
        trials = corpus()
        self.assertEqual(RATE, 44100)
        self.assertEqual(len({trial.id for trial in trials}), 24)
        self.assertEqual(len({trial.phrase for trial in trials}), 24)
        existing = {trial.phrase for trial in benchmark_corpus("all")}
        self.assertTrue(existing.isdisjoint(trial.phrase for trial in trials))
        self.assertEqual(
            Counter(trial.category for trial in trials),
            {"question": 12, "command": 6, "background": 6},
        )
        for is_question in (True, False):
            self.assertEqual(
                Counter(
                    trial.speaker
                    for trial in trials
                    if (trial.category == "question") == is_question
                ),
                {speaker: 3 for speaker in SPEAKERS},
            )

    def test_suggestions_never_count_as_automatic_acceptance(self):
        for status, suggestion, expected, automatic, review in (
            ("exact", None, "a question", "exact", "none"),
            ("mismatch", None, "a question", "accepted_wrong", "none"),
            ("rejected", "a question", "a question", "rejected", "exact"),
            ("rejected", "other words", "a question", "rejected", "wrong"),
            ("no_onset", None, "a question", "rejected", "none"),
            ("rejected", "a question", None, "rejected", "offered"),
            ("false_accept", None, None, "false_accept", "none"),
        ):
            with self.subTest(status=status, suggestion=suggestion, expected=expected):
                result = score({"status": status, "suggestion": suggestion}, expected)
                self.assertEqual(result["automatic"], automatic)
                self.assertEqual(result["manual_review"], review)

    def test_summary_counts_controls_and_times_only_automatic_exact_results(self):
        rows = [
            {
                "category": "question",
                "onset_audio_ms": 100,
                "result": {
                    "automatic": "exact",
                    "manual_review": "none",
                    "decision_from_onset_ms": 2350,
                    "decoder_processing_ms": 150,
                    "max_decoder_call_ms": 85,
                },
            },
            {
                "category": "question",
                "onset_audio_ms": 100,
                "result": {
                    "automatic": "rejected",
                    "manual_review": "exact",
                    "decision_from_onset_ms": 2550,
                    "decoder_processing_ms": 350,
                    "max_decoder_call_ms": 300,
                },
            },
            {
                "category": "command",
                "onset_audio_ms": 200,
                "result": {"automatic": "false_accept", "manual_review": "none"},
            },
            {
                "category": "background",
                "onset_audio_ms": None,
                "result": {"automatic": "rejected", "manual_review": "none"},
            },
        ]
        summary = summarize(rows)
        self.assertEqual(summary["questions"]["automatic"], {"exact": 1, "rejected": 1})
        self.assertEqual(summary["questions"]["manual_review"], {"exact": 1, "none": 1})
        self.assertEqual(summary["questions"]["median_exact_from_onset_ms"], 2350)
        self.assertEqual(summary["questions"]["median_decision_from_onset_ms"], 2450)
        self.assertEqual(summary["questions"]["median_decoder_processing_ms"], 250)
        self.assertEqual(summary["questions"]["max_decoder_call_ms"], 300)
        self.assertEqual(
            summary["controls"]["automatic"], {"false_accept": 1, "rejected": 1}
        )
        self.assertEqual(summary["controls"]["onsets"], 1)
        self.assertEqual(summary["command_controls"]["trials"], 1)
        self.assertEqual(summary["background_controls"]["trials"], 1)
        self.assertIsNone(summary["controls"]["median_exact_from_onset_ms"])


if __name__ == "__main__":
    unittest.main()
