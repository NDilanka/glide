import copy
import json
import tempfile
import unittest
from pathlib import Path

from eval import audit_voice_action as audit


def receipt(group_spec=audit.GROUPS):
    rows = []
    for section, groups in group_spec.items():
        for group, size in groups.items():
            for _ in range(size):
                index = len(rows)
                rows.append(
                    {
                        **dict.fromkeys(audit.FLAGS, False),
                        "case": index + 1,
                        "group": group,
                        "positive": section == "positive",
                        "speaker": ("slt", "awb", "rms")[index % 3],
                        "room": ("quiet", "room", "fan")[index % 3],
                        "clip_ms": 3000,
                        "wall_ms": 120,
                        "complete": True,
                        "abstained": True,
                    }
                )
    return {
        "synthetic": True,
        "paced": False,
        "sample_rate": 24_000,
        "frame_ms": 50,
        **dict.fromkeys(audit.HASHES, "0" * 64),
        "trials": rows,
        "summary": {
            "all": audit._counts(rows),
            "positive": audit._counts([row for row in rows if row["positive"]]),
            "control": audit._counts([row for row in rows if not row["positive"]]),
        },
    }


class VoiceActionEvidenceTest(unittest.TestCase):
    def test_accepts_reported_errors_and_recomputes_misses(self):
        data = receipt()
        data["trials"][0].update(correct_final=True, accepted=True, abstained=False)
        data["trials"][1].update(
            suggested=True, correct_suggestion=True, abstained=False
        )
        data["trials"][12].update(wrong_label=True, accepted=True, abstained=False)
        data["summary"] = {
            "all": audit._counts(data["trials"]),
            "positive": audit._counts(data["trials"][:12]),
            "control": audit._counts(data["trials"][12:]),
        }
        summary = audit.holdout(data)["summary"]
        self.assertEqual(summary["positive"]["correct_final"], 1)
        self.assertEqual(summary["positive"]["missed"], 11)
        self.assertEqual(summary["positive"]["suggested"], 1)
        self.assertEqual(summary["control"]["wrong_label"], 1)

    def test_rejects_transcript_fields_and_inconsistent_flags(self):
        data = receipt()
        data["trials"][0]["transcript"] = "unexpected text"
        with self.assertRaisesRegex(ValueError, "unexpected holdout trial fields"):
            audit.holdout(data)
        data = receipt()
        data["trials"][12]["previewed"] = True
        with self.assertRaisesRegex(ValueError, "control without an error flag"):
            audit.holdout(data)
        data = receipt()
        data["summary"]["positive"]["wrong_label"] = False
        with self.assertRaisesRegex(ValueError, "summary differs"):
            audit.holdout(data)

    def test_detects_host_pair_mismatch_without_requiring_cross_host_hashes(self):
        linux = receipt()
        windows = copy.deepcopy(linux)
        windows["pcm_sha256"] = "a" * 64
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for host, data in (("linux", linux), ("windows", windows)):
                for version in audit.VERSIONS:
                    (directory / f"holdout-{version}-{host}.json").write_text(
                        json.dumps(data), encoding="utf-8"
                    )
            result = audit.audit(directory)
            self.assertTrue(result["ok"])
            self.assertFalse(result["cross_host_hashes_match"]["pcm_sha256"])
            self.assertTrue(result["cross_host_hashes_match"]["whisper_sha256"])

            windows["whisper_sha256"] = "b" * 64
            (directory / "holdout-new-windows.json").write_text(
                json.dumps(windows), encoding="utf-8"
            )
            result = audit.audit(directory)
            self.assertFalse(result["ok"])
            self.assertEqual(result["paired_hosts"], ["linux"])
            self.assertIn("whisper_sha256", result["invalid"]["windows"])

    def test_transfer_uses_its_own_coverage_and_pairs_trial_metadata(self):
        data = receipt(audit.TRANSFER_GROUPS)
        with self.assertRaisesRegex(ValueError, "missing holdout clips"):
            audit.holdout(data)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for host in audit.HOSTS:
                for version in audit.VERSIONS:
                    (directory / f"transfer-{version}-{host}.json").write_text(
                        json.dumps(data), encoding="utf-8"
                    )

            result = audit.audit(directory, suite="transfer")
            self.assertTrue(result["ok"])
            self.assertEqual(result["paired_hosts"], list(audit.HOSTS))
            summary = result["validated"]["transfer-new-linux.json"]["summary"]
            self.assertEqual(summary["all"]["clips"], 16)
            self.assertEqual(summary["positive"]["missed"], 8)

            filename = "transfer-new-linux.json"
            data["trials"][0]["clip_ms"] += 50
            (directory / filename).write_text(json.dumps(data), encoding="utf-8")
            result = audit.audit(directory, suite="transfer")
            self.assertFalse(result["ok"])
            self.assertEqual(result["paired_hosts"], ["windows"])
            self.assertIn("trial metadata differs", result["invalid"]["linux"])

            data["trials"][0]["group"] = "repair"
            (directory / filename).write_text(json.dumps(data), encoding="utf-8")
            result = audit.audit(directory, suite="transfer")
            self.assertFalse(result["ok"])
            self.assertIn("missing holdout coverage", result["invalid"][filename])

    def test_fresh_receipts_allow_kal_and_keep_voice_validation(self):
        data = receipt(audit.TRANSFER_GROUPS)
        data["trials"][0]["speaker"] = "kal"
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for host in audit.HOSTS:
                for version in audit.VERSIONS:
                    (directory / f"fresh-{version}-{host}.json").write_text(
                        json.dumps(data), encoding="utf-8"
                    )
            self.assertTrue(audit.audit(directory, suite="fresh")["ok"])
        data["trials"][0]["speaker"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unexpected holdout acoustics"):
            audit.holdout(data, groups=audit.TRANSFER_GROUPS)

    def test_approval_counts_and_flags(self):
        data = dict.fromkeys(audit.JOURNAL_FLAGS, True)
        data.update(
            browser_version="1.2.3.4", clicks_before_approval=0, clicks_after_approval=1
        )
        self.assertEqual(audit.journal(data), data)
        for changes in (
            {"clicks_before_approval": 1},
            {"clicks_after_approval": True},
            {"track_loss_blocked": False},
            {"transcript": "private"},
        ):
            with self.assertRaises(ValueError):
                audit.journal({**data, **changes})

    def test_attended_cannot_approve_without_listening(self):
        flags = dict.fromkeys(
            (
                "synthetic",
                "started",
                "listening",
                "reviewed",
                "matched",
                "approved",
                "verified",
            ),
            False,
        )
        self.assertEqual(audit.attended(flags, 1), flags)
        for item in (
            {"approved": True},
            {"listening": True},
            {"transcript": "private"},
        ):
            with self.assertRaises(ValueError):
                audit.attended({**flags, **item}, 1)

    def test_live_success_requires_an_uninterrupted_completed_turn(self):
        row = audit.read_json(
            (audit.EVIDENCE / "attended-direct-windows.json").read_text()
        )
        self.assertTrue(audit.attended(row, 4)["verified"])
        for changes in (
            {"end": False},
            {"gap": True},
            {"final": False},
            {"approved": False},
            {"listen_to_review_ms": -1},
        ):
            with self.assertRaises(ValueError):
                audit.attended({**row, **changes}, 4)

    def test_reports_missing_receipts(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = audit.audit(Path(temporary))
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["missing"]), 4)


if __name__ == "__main__":
    unittest.main()
