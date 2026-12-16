"""Check the unseen corpus and original receipts without rerunning either parser."""

import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from . import check_locator_language as language
from . import check_locator_unseen as unseen

_FROZEN_DATA_SHA256 = "fcad49f35a3c615998528805ee7d32d568df171d902f91685eebf86b216a5ccf"
_EVIDENCE = Path(__file__).resolve().parents[1] / "evidence" / "review"


class LocatorUnseenTests(unittest.TestCase):
    def test_frozen_data_and_coverage(self):
        payload = [
            unseen._LABELS,
            [(case.text, case.target, case.kind, case.last) for case in unseen._CASES],
        ]
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        self.assertEqual(hashlib.sha256(data).hexdigest(), _FROZEN_DATA_SHA256)
        self.assertTrue(set(unseen._LABELS).isdisjoint(language._LABELS))

        positives = [case for case in unseen._CASES if case.target]
        controls = [case for case in unseen._CASES if not case.target]
        self.assertEqual((len(positives), len(controls)), (24, 24))
        self.assertEqual(len({case.text for case in unseen._CASES}), 48)
        self.assertEqual(
            Counter(case.group for case in positives),
            {"direct": 5, "polite": 6, "indirect": 6, "repair": 7},
        )
        self.assertEqual(
            Counter(case.group for case in controls),
            {
                "cancelled": 5,
                "quoted": 3,
                "reported": 1,
                "absent": 3,
                "compound": 4,
                "duplicate": 2,
                "literal_ambiguity": 2,
                "action": 4,
            },
        )
        self.assertEqual({case.kind for case in positives}, {"point", "circle"})

    def test_original_measurements(self):
        for name, typed, corroborate in (("baseline", 4, 6), ("initial", 7, 7)):
            with self.subTest(receipt=name):
                receipt = json.loads(
                    (_EVIDENCE / f"locator-unseen-{name}.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(
                    receipt,
                    {
                        locator: {
                            "positive": {
                                "trials": 24,
                                "correct": correct,
                                "missed": 24 - correct,
                                "wrong": 0,
                            },
                            "control": {"trials": 24, "abstained": 24, "activated": 0},
                        }
                        for locator, correct in (
                            ("typed", typed),
                            ("corroborate", corroborate),
                        )
                    },
                )

    def test_shared_check_uses_the_unseen_fixture(self):
        scores = {
            "positive": {"cases": 24, "passed": 7, "missed": 17, "wrong": 0},
            "control": {"cases": 24, "passed": 24, "activated": 0},
        }
        with patch.object(
            language, "check", return_value={"typed": scores, "corroborate": scores}
        ) as check:
            result = unseen.check()
        check.assert_called_once_with(labels=unseen._LABELS, cases=unseen._CASES)
        self.assertEqual(result["typed"]["positive"]["correct"], 7)
        self.assertEqual(result["corroborate"]["control"]["abstained"], 24)


if __name__ == "__main__":
    unittest.main()
