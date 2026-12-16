"""Recheck matched voice replay evidence without native audio dependencies."""

import unittest
from pathlib import Path

from eval.audit_steering import read_json
from eval.audit_turns import MODEL_HASHES, journal_check, offsets, paced
from eval.audit_voice_action import HOSTS, vale
from eval.transcription_pairs import score_pairs

HERE = Path(__file__).resolve().parents[1] / "evidence" / "phrases"
SETS = ("holdout", "unseen", "challenge", "transfer", "studio")


def receipts(host):
    for suite in SETS:
        current = HERE / f"{suite}-new-{host}.json"
        baseline = HERE.parent / "transfer" / current.name
        if suite == "studio":
            baseline = HERE / f"studio-old-{host}.json"
        yield baseline, current


def receipt(name, host):
    return read_json((HERE / f"{name}-{host}.json").read_text(encoding="utf-8"))


class PhraseEvidence(unittest.TestCase):
    def test_steering(self):
        for host in HOSTS:
            report = score_pairs(receipts(host))
            summary = report["overall"]
            self.assertEqual(summary["trials"], 104)
            self.assertEqual(summary["after"]["wrong_finals"], 0)
            for _, current in receipts(host):
                data = read_json(current.read_text(encoding="utf-8"))
                self.assertTrue(all(row["complete"] for row in data["trials"]))
                self.assertFalse(any(row["suggested"] for row in data["trials"]))

    def test_slow_noise_and_repair(self):
        expected = [
            (t, p)
            for t in ("request", "repair", "cancel", "negate", "noise")
            for p in ("gated", "varying")
        ]
        for host in HOSTS:
            old, new = (receipt("noise-" + v, host) for v in ("old", "new"))
            for r in (old, new):
                self.assertIs(r["synthetic"], True)
                self.assertIs(r["paced"], False)
                self.assertEqual(
                    [(t["kind"], t["profile"]) for t in r["trials"]], expected
                )
            for key in MODEL_HASHES:
                self.assertEqual(old[key], new[key])
                self.assertEqual(new[key], receipt("studio-new", host)[key])
            for a, b in zip(old["trials"], new["trials"], strict=True):
                for k in ("pcm_sha256", "last_sound_ms", "duration_ms"):
                    self.assertEqual(a[k], b[k])
                self.assertRegex(a["pcm_sha256"], r"^[a-f0-9]{64}$")
                self.assertTrue(b["passed"])
                self.assertFalse(b["wrong_final"] or b["suggestions"])
                self.assertEqual(b["finals"], int(b["kind"] in ("request", "repair")))
                self.assertEqual(b["starts"], b["ends"])
                if b["kind"] == "noise":
                    self.assertEqual(b["starts"], 0)
                    self.assertIsNone(b["endpoint_ms"])
                else:
                    self.assertEqual(a["starts"], 1)
                    self.assertIsNone(a["endpoint_ms"])
                    self.assertEqual(a["ends"], 0)
                    self.assertEqual(b["starts"], 1)
                    self.assertLess(b["last_sound_ms"], b["endpoint_ms"])
                    self.assertLessEqual(b["endpoint_ms"], b["duration_ms"])

    def test_browser_and_paced_review(self):
        for host in HOSTS:
            journal_check(receipt("journal", host))
            vale(receipt("vale", host))
            sweep = offsets(receipt("offsets", host))
            self.assertEqual(sweep, {"offsets": 9600, "early": 0, "missing": 0})
            scores = paced(receipt("paced", host), prior=False)["summary"]["all"]
            self.assertEqual(
                scores["wrong_final"] + scores["premature_decisions"] + scores["gap"], 0
            )
