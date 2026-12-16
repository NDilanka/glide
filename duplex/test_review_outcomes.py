"""Score paced speech decisions without inferring offers from a prefix or endpoint."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from . import check_review_outcomes as panel
from .check_review_pauses import Trial
from .review_stream import ReviewStream


class ReviewOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.separate = Trial(
            "separate-slt-1150",
            "separate",
            "separate",
            55,
            ("Menu", "Calendar", "Toolbar"),
            28800,
            24000,
            bytes(range(200)) * 300,
        )
        self.result = {
            "status": "end",
            "offer": "",
            "finals": [],
            "suggestions": [],
            "terminal_ms": 800,
            "consumed_ms": 800,
            "endpoints": [700],
            "superseded_checks": 0,
            "evidence": {},
        }

    def test_first_and_second_are_separate_reviews(self):
        self.assertEqual(panel.expected(self.separate), ("Menu", "Menu", "Calendar"))
        second = panel.second_request(self.separate)
        self.assertEqual(panel.expected(second), ("Calendar", "Calendar", ""))
        self.assertIsNone(second.branch_sample)
        self.assertEqual(second.pcm, self.separate.pcm[(24000 - 6000) * 2 :])
        self.assertEqual(second.last_sample, 10800)
        result = {**self.result, "offer": "Calendar", "finals": ["Calendar"]}
        first = panel.score(self.separate, result)
        self.assertTrue(first["second_offered_as_first"] and first["wrong_offer"])
        self.assertTrue(panel.score(second, result)["correct_offer"])

    def test_early_confirmed_prefix_is_wrong_for_both_repair_and_veto(self):
        for key in ("fresh-00", "fresh-04"):
            trial = replace(self.separate, ident=key, cohort="fresh")
            _, initial, _ = panel.expected(trial)
            flags = panel.score(
                trial, {**self.result, "offer": initial, "finals": [initial]}
            )
            self.assertTrue(flags["wrong_offer"])
            self.assertTrue(flags["stale_initial_offer"])
            self.assertTrue(
                flags["terminal_before_suffix"] and flags["input_left_at_terminal"]
            )
            self.assertFalse(flags["correct_offer"])

    def test_discarded_and_suggested_events_never_become_review_offers(self):
        trial = replace(self.separate, ident="fresh-04", cohort="fresh")
        flags = panel.score(
            trial, {**self.result, "finals": ["Schedule"], "suggestions": ["Inbox"]}
        )
        self.assertTrue(flags["wrong_suggestion"] and flags["wrong_final_event"])
        self.assertFalse(flags["review_offered"])
        failed = panel.score(trial, {**self.result, "status": "gap"})
        self.assertFalse(failed["complete"] or failed["no_review_offer"])

    def test_observation_preserves_verifier_decision_and_records_disagreement(self):
        self.enterContext(patch("duplex.local_stream.SpeechActivity"))
        stream = panel._Observed(object(), object(), consent=True)
        stream._names = [("menu", "Menu"), ("calendar", "Calendar")]
        with patch.object(
            ReviewStream, "_decision", return_value=("clear", "")
        ) as decide:
            actual = stream._decision(
                "show the menu", "show the menu", "show the calendar", "Calendar"
            )
        self.assertEqual(actual, ("clear", ""))
        decide.assert_called_once()
        self.assertTrue(stream.evidence["conflicting_named_labels"])
        self.assertFalse(stream.evidence["all_readings_named_same_label"])
        self.assertTrue(stream.evidence["whisper_grounded"])

    def test_new_onset_during_pending_check_counts_only_the_discarded_check(self):
        self.enterContext(patch("duplex.local_stream.SpeechActivity"))
        stream = panel._Observed(object(), object(), consent=True)
        self.enterContext(patch("duplex.checked_stream._ambient_level", return_value=0))
        stream._active_check = (object(), "", "")
        stream._emit("speech")
        self.assertEqual(stream.superseded_checks, 1)
        self.assertIsNone(stream._active_check)
        stream._emit("speech")
        self.assertEqual(stream.superseded_checks, 1)


if __name__ == "__main__":
    unittest.main()
