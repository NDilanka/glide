"""Validate the fixture and generated input for the fresh replay."""

import os
import shutil
import subprocess
import unittest
from collections import Counter
from importlib.util import find_spec
from pathlib import Path

from eval.audit_voice_action import SPEAKERS, TRANSFER_GROUPS

from . import check_steer_challenge as challenge
from . import check_steer_fresh as fresh
from . import check_steer_holdout as holdout
from . import check_steer_studio as studio
from . import check_steer_transfer as transfer
from . import check_steer_unseen as unseen


def _corpus_lines(suite):
    return {
        line.casefold()
        for case in suite._CASES
        for line in (*case.parts, case.nearby)
        if line
    }


class SteeringFreshTests(unittest.TestCase):
    def test_independent_fixture_and_new_voice_coverage(self):
        labels = Counter(label.casefold() for label in fresh._LABELS)
        self.assertEqual(
            {label: count for label, count in labels.items() if count > 1},
            {fresh._DUPLICATE.casefold(): 2},
        )
        for other in (holdout, unseen, challenge, transfer, studio):
            self.assertTrue(
                labels.keys().isdisjoint(label.casefold() for label in other._LABELS)
            )
            self.assertTrue(_corpus_lines(fresh).isdisjoint(_corpus_lines(other)))
            self.assertNotIn("kal", {case.speaker for case in other._CASES})

        for side, positive in (("positive", True), ("control", False)):
            cases = [case for case in fresh._CASES if bool(case.target) == positive]
            self.assertEqual(
                Counter(case.group for case in cases), TRANSFER_GROUPS[side]
            )
            self.assertEqual(Counter(case.speaker for case in cases)["kal"], 5)
            self.assertEqual({case.speaker for case in cases}, set(SPEAKERS))
            self.assertEqual({case.room for case in cases}, {"quiet", "fan", "room"})
            for case in cases:
                self.assertEqual(bool(case.pause_ms), len(case.parts) > 1)
                for label in filter(None, (case.target, case.initial)):
                    self.assertEqual(labels[label.casefold()], 1)
                    self.assertIn(label.casefold(), " ".join(case.parts))

    def test_card_ocr_preserves_unique_and_duplicate_labels(self):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            self.skipTest("Set GLIDE_TESSDATA to an English tessdata directory")
        scene, digest = transfer._read_card(
            Path(tessdata), fresh._LABELS, fresh._DUPLICATE
        )
        self.assertEqual(set(scene.labels), set(fresh._LABELS) - {fresh._DUPLICATE})
        self.assertEqual(scene.ambiguous, (fresh._DUPLICATE,))
        self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_flite_generates_frame_aligned_pcm_for_every_case(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not find_spec("numpy"):
            self.skipTest("Requires FFmpeg/Flite and NumPy")
        flite = subprocess.run(
            [ffmpeg, "-hide_banner", "-filters"],
            capture_output=True,
            check=True,
            text=True,
        )
        if " flite " not in flite.stdout:
            self.skipTest("Requires FFmpeg with Flite")
        for seed, case in enumerate(fresh._CASES, fresh._SEED):
            with self.subTest(case=seed - fresh._SEED + 1):
                pcm = holdout._clip(case, seed)
                self.assertGreater(len(pcm), holdout._FRAME_BYTES)
                self.assertEqual(len(pcm) % holdout._FRAME_BYTES, 0)
                self.assertTrue(any(pcm))


if __name__ == "__main__":
    unittest.main()
