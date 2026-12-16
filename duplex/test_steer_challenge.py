"""Validate the frozen challenge coverage and its OCR card."""

import os
import unittest
from collections import Counter
from pathlib import Path

from eval.audit_voice_action import GROUPS

from . import check_steer_challenge as challenge
from . import check_steer_holdout as holdout
from . import check_steer_unseen as unseen


class SteeringChallengeTests(unittest.TestCase):
    def test_matching_holdout_coverage_with_independent_examples(self):
        labels = Counter(challenge._LABELS)
        self.assertEqual(
            {label: count for label, count in labels.items() if count > 1},
            {challenge._DUPLICATE: 2},
        )
        for older in (holdout, unseen):
            self.assertTrue(labels.keys().isdisjoint(older._LABELS))
            self.assertTrue(
                {line for case in challenge._CASES for line in case.parts}.isdisjoint(
                    line for case in older._CASES for line in case.parts
                )
            )

        for group, positive in (("positive", True), ("control", False)):
            cases = [case for case in challenge._CASES if bool(case.target) == positive]
            self.assertEqual(Counter(case.group for case in cases), GROUPS[group])
            self.assertEqual(
                Counter(case.room for case in cases), {"quiet": 4, "room": 4, "fan": 4}
            )
            self.assertEqual(
                Counter(case.speaker for case in cases), {"awb": 4, "rms": 4, "slt": 4}
            )

        for case in challenge._CASES:
            self.assertEqual(bool(case.pause_ms), len(case.parts) > 1)
            if case.initial:
                self.assertEqual(case.group, "repair")
                self.assertNotEqual(case.target, case.initial)
            for label in filter(None, (case.target, case.initial)):
                self.assertEqual(labels[label], 1)
                self.assertIn(label.casefold(), " ".join(case.parts))

    def test_card_ocr_reads_unique_labels_and_duplicate(self):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            self.skipTest("Set GLIDE_TESSDATA to an English tessdata directory")
        scene, digest = challenge._read_card(Path(tessdata))
        self.assertEqual(len(scene.labels), 8)
        self.assertEqual(scene.ambiguous, (challenge._DUPLICATE,))
        self.assertRegex(digest, r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
