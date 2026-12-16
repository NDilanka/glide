"""Check transfer corpus coverage, independence, and OCR."""

import os
import unittest
from collections import Counter
from pathlib import Path

from . import check_steer_challenge as challenge
from . import check_steer_holdout as holdout
from . import check_steer_transfer as transfer
from . import check_steer_unseen as unseen


def _lines(cases):
    return {line for case in cases for line in (*case.parts, case.nearby) if line}


class SteeringTransferTests(unittest.TestCase):
    def test_corpus_coverage_with_new_examples(self):
        labels = Counter(transfer._LABELS)
        self.assertEqual(
            {label: n for label, n in labels.items() if n > 1},
            {transfer._DUPLICATE: 2},
        )
        for older in (holdout, unseen, challenge):
            self.assertTrue(labels.keys().isdisjoint(older._LABELS))
            self.assertTrue(_lines(transfer._CASES).isdisjoint(_lines(older._CASES)))

        for positive, groups in (
            (True, {"simple": 3, "alternate": 2, "repair": 3}),
            (
                False,
                {"ambiguous": 2, "negation": 2, "nearby": 2, "absent": 1, "action": 1},
            ),
        ):
            cases = [case for case in transfer._CASES if bool(case.target) == positive]
            self.assertEqual(Counter(case.group for case in cases), groups)
            self.assertEqual({case.speaker for case in cases}, {"slt", "rms", "awb"})
            self.assertEqual({case.room for case in cases}, {"quiet", "fan", "room"})

        for case in transfer._CASES:
            self.assertEqual(bool(case.pause_ms), len(case.parts) > 1)
            if case.initial:
                self.assertEqual(case.group, "repair")
                self.assertNotEqual(case.target, case.initial)
            for label in filter(None, (case.target, case.initial)):
                self.assertEqual(labels[label], 1)
                self.assertIn(label.casefold(), " ".join(case.parts))

    def test_card_reads_unique_labels_and_duplicate(self):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            self.skipTest("Set GLIDE_TESSDATA to an English tessdata directory")
        scene, digest = transfer._read_card(Path(tessdata))
        self.assertEqual(len(scene.labels), 8)
        self.assertEqual(scene.ambiguous, (transfer._DUPLICATE,))
        self.assertRegex(digest, r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
