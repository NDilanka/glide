"""Negative controls for the decisions made by the host and visual provider."""

import unittest
from unittest.mock import patch

import ground
import run


class GroundTest(unittest.TestCase):
    def test_reject_ambiguous_uncertain_and_offscreen_text(self):
        def word(x=10, score=95, text="Atlas"):
            return f"5\t1\t1\t1\t1\t1\t{x}\t20\t24\t14\t{score}\t{text}\n"

        def read(rows):
            return ground.unique_match("header\n" + rows, "Atlas", 100, 100)

        self.assertEqual(read(word()), (10, 20, 24, 14, 95))
        for rows in (
            word(score=33),
            word(x=-1),
            word(x=80),
            word(text="Atlas2"),
            word() + word(x=48, score=50),
            word(score="nan"),
            "",
        ):
            self.assertIsNone(read(rows))

    def test_second_model_disagreement_fails_closed(self):
        header = {"width": 100, "height": 90, "instruction": "River"}
        with (
            patch("ground.subprocess.run"),
            patch("ground.unique_match", return_value=(20, 20, 32, 16, 97)),
        ):
            for answer in ("Lemon", "River or Lemon", "", "Blue"):
                with patch("ground.transcribe", return_value=answer):
                    self.assertEqual(
                        ground.infer(header, bytes(27000), True)["status"], "abstain"
                    )

    def test_events_and_file_bytes_are_both_required(self):
        files = [{"name": "river-3.txt", "payload": "Glide receipt 3 river\n"}]
        click = {"slug": "river", "at_ms": 420}
        receipt = {"seed": 3, "clicks": [click], "ready_ms": 350}
        self.assertTrue(run.verify(3, "River", receipt, files))
        for events in (
            [],
            [click, click],
            [dict(click, slug="atlas")],
            [dict(click, at_ms=200)],
        ):
            self.assertFalse(
                run.verify(3, "River", dict(receipt, clicks=events), files)
            )
        for invalid in (
            [],
            files + files,
            [dict(files[0], name="atlas-3.txt")],
            [dict(files[0], payload="Glide receipt 3 river\r\n")],
        ):
            self.assertFalse(run.verify(3, "River", receipt, invalid))

    def test_a_miss_is_retained_at_timeout(self):
        row = {
            "controller": {},
            "label": "River",
            "arm": "continuous",
            "verified": False,
            "receipt": {"clicks": [{"slug": None}]},
            "scored_ms": 4000,
        }
        stats = run.summarize([row])["continuous"]
        self.assertEqual((stats["p50_ms"], stats["unintended_clicks"]), (4000, 1))


if __name__ == "__main__":
    unittest.main()
