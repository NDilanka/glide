"""Guard the frozen synthetic transfer panel and its blinded scorekeeping."""

import unittest

from . import check_voice_transfer as panel


class VoiceTransferTests(unittest.TestCase):
    def test_fixture_matches_preregistered_panel(self):
        receipt = {
            "voices": panel.VOICES,
            "labels": panel.LABELS,
            "ambiguous": panel.AMBIGUOUS,
            "cases": panel.CASES,
            "wpm": panel.WPM,
            "seed": panel.SEED,
        }
        self.assertEqual(
            panel._digest(receipt),
            "0c6c25ccd9e028f39a894bf74a6968e672b060317a6c38b8998fb2e77d5d51f6",
        )

    def test_each_positive_and_control_counts_once_despite_repeated_events(self):
        key = {
            "one": ("voice", "repair", "Old", "New", 9000),
            "two": ("voice", "retraction", "Old", "", 9000),
            "three": ("voice", "duplicate", "", "", 9000),
            "four": ("voice", "direct", "", "Other", 9000),
        }
        predictions = {
            "three": ("end", [("suggest", "Old", 8), ("suggest", "Old", 9)]),
            "two": ("end", [("preview", "Old", 1), ("final", "Old", 4)]),
            "one": (
                "end",
                [("preview", "Wrong", 2), ("preview", "Wrong", 3), ("final", "New", 8)],
            ),
            "four": ("gap", []),
        }
        out = panel.score(key, predictions)
        for name, count in {
            "clips": 4,
            "correct_final": 1,
            "wrong_final": 1,
            "missed_positive": 1,
            "control_final": 1,
            "control_suggestion": 1,
            "control_abstained": 0,
            "control_with_preview": 1,
            "clip_with_wrong_preview": 1,
            "early_final": 1,
            "failed_or_timed_out": 1,
        }.items():
            with self.subTest(name=name):
                self.assertEqual(out["summary"][name], count)
        self.assertEqual(out["by_voice"]["voice"], out["summary"])
        self.assertEqual(out["by_kind"]["repair"]["correct_final"], 1)

    def test_failures_and_missing_predictions_cannot_be_counted_as_abstentions(self):
        expected = {"id": ("v", "negative", "", "", 2400)}
        with self.assertRaises(ValueError):
            panel.score(expected, {})
        self.assertEqual(
            panel.score(expected, {"id": ("timeout", [])})["summary"][
                "control_abstained"
            ],
            0,
        )
        self.assertEqual(
            panel.score(expected, {"id": ("end", [])})["summary"]["control_abstained"],
            1,
        )


if __name__ == "__main__":
    unittest.main()
