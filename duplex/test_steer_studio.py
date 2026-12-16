"""Check that the studio fixture is independent and replayable."""

import io
import json
import os
import sys
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from eval.audit_voice_action import TRANSFER_GROUPS

from . import check_steer_challenge as challenge
from . import check_steer_holdout as holdout
from . import check_steer_studio as studio
from . import check_steer_transfer as transfer
from . import check_steer_unseen as unseen


class SteeringStudioTests(unittest.TestCase):
    def test_independent_vocabulary_and_corpus_coverage(self):
        labels = Counter(label.casefold() for label in studio._LABELS)
        self.assertEqual(
            {label: count for label, count in labels.items() if count > 1},
            {studio._DUPLICATE.casefold(): 2},
        )
        for other in (holdout, unseen, challenge, transfer):
            self.assertTrue(
                labels.keys().isdisjoint(label.casefold() for label in other._LABELS)
            )
        for positive, groups in (
            (True, TRANSFER_GROUPS["positive"]),
            (False, TRANSFER_GROUPS["control"]),
        ):
            cases = [case for case in studio._CASES if bool(case.target) == positive]
            self.assertEqual(Counter(case.group for case in cases), groups)
            self.assertEqual({case.speaker for case in cases}, {"slt", "rms", "awb"})
            self.assertEqual({case.room for case in cases}, {"quiet", "fan", "room"})
            for case in cases:
                self.assertEqual(len(case.parts) > 1, bool(case.pause_ms))
                for label in filter(None, (case.target, case.initial)):
                    self.assertEqual(labels[label.casefold()], 1)
                    self.assertIn(label.casefold(), " ".join(case.parts))

    def test_replayed_card_matches_and_differs_from_transfer(self):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            self.skipTest("Set GLIDE_TESSDATA to an English tessdata directory")
        tessdata = Path(tessdata)

        scene, digest = transfer._read_card(tessdata, studio._LABELS, studio._DUPLICATE)
        self.assertEqual(set(scene.labels), set(studio._LABELS) - {studio._DUPLICATE})
        self.assertEqual(scene.ambiguous, (studio._DUPLICATE,))
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(
            transfer._read_card(tessdata, studio._LABELS, studio._DUPLICATE),
            (scene, digest),
        )
        other_scene, other_digest = transfer._read_card(tessdata)
        self.assertTrue(set(scene.labels).isdisjoint(other_scene.labels))
        self.assertNotEqual(digest, other_digest)

    def test_cli_passes_the_studio_fixture_to_shared_runner(self):
        argv = [
            "studio",
            "--model",
            "vosk",
            "--tessdata",
            "ocr",
            "--question-model",
            "q",
        ]
        output = io.StringIO()
        with (
            patch.object(sys, "argv", argv),
            patch.object(transfer, "check", return_value={"synthetic": True}) as check,
            redirect_stdout(output),
        ):
            studio.main()
        check.assert_called_once_with(
            Path("vosk"),
            Path("ocr"),
            Path("q"),
            labels=studio._LABELS,
            duplicate=studio._DUPLICATE,
            cases=studio._CASES,
            seed=850,
        )
        self.assertEqual(json.loads(output.getvalue()), {"synthetic": True})


if __name__ == "__main__":
    unittest.main()
