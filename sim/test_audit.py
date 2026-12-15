"""Negative controls for the desktop evidence checker."""

import copy
import json
import unittest
from pathlib import Path

if __package__:
    from .audit import audit
else:
    from audit import audit

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence"


class EvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = json.loads((EVIDENCE / "sim-linux.json").read_text())

    def test_complete_run(self):
        audit(self.original)

    def test_reject_tampering(self):
        for name, mutate in {
            "wrong object": lambda r: r[0]["after"]["files"][1].update(
                folder="archive"
            ),
            "unrelated change": lambda r: r[4]["after"]["windows"]["files"].update(x=0),
            "actual bytes": lambda r: r[8]["downloads"][0].update(content="wrong"),
            "stray": lambda r: r[2]["after"]["clicks"].append({"target": "stray"}),
            "old point": lambda r: r[3]["steps"][0]["calls"][-1].update(point=[0, 0]),
            "cancelled": lambda r: r[1]["steps"][0]["calls"][-1].update(cancelled=True),
            "missing check": lambda r: r[5]["steps"][0].update(recaptures=0),
            "unmatched": lambda r: r[6].update(initial_pixels="different"),
            "missing row": lambda r: r.pop(),
        }.items():
            with self.subTest(name=name):
                report = copy.deepcopy(self.original)
                mutate(report["trials"])
                with self.assertRaises(ValueError):
                    audit(report)

    def test_reject_false_latency(self):
        report = copy.deepcopy(self.original)
        report["summary"]["serial"]["p50_ms"] = 0
        with self.assertRaises(ValueError):
            audit(report)
