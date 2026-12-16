"""Check coverage and scoring for the frozen typed locator assessment."""

import io
import json
import sys
import unittest
from collections import Counter
from contextlib import redirect_stdout
from unittest.mock import patch

from . import check_locator_language as language
from . import check_steer_challenge as challenge
from . import check_steer_fresh as fresh
from . import check_steer_holdout as holdout
from . import check_steer_studio as studio
from . import check_steer_transfer as transfer
from . import check_steer_unseen as unseen


class LocatorLanguageTests(unittest.TestCase):
    def test_balanced_requests_and_controls_use_new_labels(self):
        positives = [case for case in language._CASES if case.target]
        controls = [case for case in language._CASES if not case.target]
        self.assertEqual((len(positives), len(controls)), (24, 24))
        self.assertEqual(
            Counter(case.group for case in positives),
            {"direct": 4, "polite": 6, "indirect": 7, "repair": 7},
        )
        self.assertEqual(
            Counter(case.group for case in controls),
            {
                "cancelled": 5,
                "quoted": 3,
                "absent": 3,
                "compound": 4,
                "duplicate": 2,
                "action": 4,
                "literal_ambiguity": 3,
            },
        )
        labels = Counter(label.casefold() for label in language._LABELS)
        self.assertTrue(all(" " in label for label in labels))
        self.assertEqual(
            {key: n for key, n in labels.items() if n > 1}, {"floor plans": 2}
        )
        for other in (holdout, unseen, challenge, transfer, studio, fresh):
            self.assertTrue(
                labels.keys().isdisjoint(label.casefold() for label in other._LABELS)
            )
        self.assertEqual(len({case.text for case in language._CASES}), 48)
        for case in positives:
            self.assertEqual(labels[case.target.casefold()], 1)
        self.assertEqual({case.kind for case in positives}, {"point", "circle"})

    def test_decision_counts_require_correct_operation_and_target(self):
        cases = (
            language.Case("direct", "positive", "Example Label"),
            language.Case("direct", "missed", "Example Label"),
            language.Case("direct", "wrong", "Example Label", "circle"),
            language.Case("quoted", "control"),
            language.Case("action", "activated"),
        )
        abstain = ("abstain", "")
        replies = {
            "positive": ("point", "Example Label"),
            "missed": abstain,
            "wrong": ("point", "Example Label"),
            "control": abstain,
            "activated": ("clear", ""),
        }
        with patch.object(language, "_CASES", cases):
            result = language._score(lambda case: replies[case.text], abstain)
        self.assertEqual(
            result,
            {
                "positive": {"cases": 3, "passed": 1, "missed": 1, "wrong": 1},
                "control": {"cases": 2, "passed": 1, "activated": 1},
            },
        )

    def test_cli_returns_nonzero_when_a_locator_does_not_pass(self):
        for passed in (True, False):
            output = io.StringIO()
            with (
                patch.object(sys, "argv", ["check_locator_language"]),
                patch.object(language, "check", return_value={"passed": passed}),
                redirect_stdout(output),
            ):
                self.assertEqual(language.main(), 0 if passed else 1)
            self.assertEqual(json.loads(output.getvalue()), {"passed": passed})


if __name__ == "__main__":
    unittest.main()
