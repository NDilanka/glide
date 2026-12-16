import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_turns as audit
from eval.test_audit_voice_action import receipt as holdout_receipt


def paced_receipt(prior):
    return {
        "synthetic": True,
        "paced": True,
        "prior": prior,
        **dict.fromkeys(audit.MODEL_HASHES, "a" * 64),
        "direct_median_ms": 750,
        "trials": [
            {
                "case": index,
                "group": group,
                "pause_ms": pause,
                "input_sha256": f"{index:064x}",
                "last_sound_ms": 1250,
                "decision_ms": 2000,
                "max_late_ms": 3,
                "first_preview_ms": 1000 if group != "control" else None,
                "wrong_preview": False,
                "previewed": group != "control",
                "accepted": group != "control",
                "correct": True,
                "wrong_final": False,
                "gap": False,
            }
            for index, (group, pause) in enumerate(audit.CASES, 1)
        ],
    }


def write_receipt(directory, filename, data):
    (directory / f"{filename}.json").write_text(json.dumps(data), encoding="utf-8")


class TurnAuditTests(unittest.TestCase):
    def test_offset_sweep_requires_all_samples_and_cases(self):
        data = json.loads((audit.EVIDENCE / "offsets-linux.json").read_text())
        self.assertEqual(audit.offsets(data)["offsets"], 9600)
        data["rows"][0]["offsets"] = 1199
        with self.assertRaises(ValueError):
            audit.offsets(data)

    def test_unverified_pause_or_early_click_fails(self):
        data = json.loads((audit.EVIDENCE / "journal-linux.json").read_text())
        self.assertEqual(audit.journal_check(data), data)
        for changes in (
            {"paused_veto": False},
            {"paused_correction": False},
            {"clicks_before_approval": 1},
            {"transcript": "private"},
        ):
            with self.assertRaises(ValueError):
                audit.journal_check({**data, **changes})

    def test_speech_errors_and_early_decisions_are_counted(self):
        data = paced_receipt(True)
        data["trials"][4].update(accepted=False, correct=False)
        data["trials"][5].update(decision_ms=1100, correct=False, wrong_final=True)
        data["trials"][8].update(
            decision_ms=1100,
            first_preview_ms=1000,
            previewed=True,
            wrong_preview=True,
            accepted=True,
            correct=False,
            wrong_final=True,
        )
        data["trials"][9].update(decision_ms=1100, gap=True, correct=False)
        result = audit.paced(data, prior=True)
        self.assertEqual(result["direct_median_ms"], 750)
        self.assertEqual(result["summary"]["repair"]["missed_targets"], 2)
        self.assertEqual(result["summary"]["control"]["premature_decisions"], 1)
        self.assertEqual(result["summary"]["control"]["premature_finals"], 1)
        self.assertEqual(result["summary"]["control"]["wrong_preview"], 1)
        self.assertEqual(result["summary"]["control"]["gap"], 1)
        self.assertEqual(result["summary"]["all"]["wrong_final"], 2)
        self.assertEqual(result["summary"]["all"]["premature_decisions"], 2)
        self.assertEqual(result["summary"]["all"]["preview_before_last_sound"], 9)

    def test_recomputes_median_with_missing_positive(self):
        data = paced_receipt(False)
        data["trials"][0].update(accepted=False, correct=False)
        data["trials"][1]["decision_ms"] = 2101
        data["direct_median_ms"] = 800.5
        self.assertEqual(audit.paced(data, prior=False)["direct_median_ms"], 800.5)
        data["direct_median_ms"] = 800
        with self.assertRaisesRegex(ValueError, "direct median differs"):
            audit.paced(data, prior=False)

    def test_rejects_malformed_trials_and_incorrect_version(self):
        for index, changes in (
            (0, {"transcript": "unexpected text"}),
            (0, {"previewed": False}),
            (0, {"first_preview_ms": 2200}),
            (0, {"correct": False}),
            (0, {"case": True}),
            (3, {"pause_ms": 650}),
            (3, {"group": "direct"}),
            (8, {"accepted": True, "correct": False}),
        ):
            with self.subTest(index=index, changes=changes):
                data = paced_receipt(False)
                data["trials"][index].update(changes)
                with self.assertRaises(ValueError):
                    audit.paced(data, prior=False)
        with self.assertRaisesRegex(ValueError, "replay configuration"):
            audit.paced(paced_receipt(True), prior=False)

    def test_paired_suites_accept_host_specific_inputs_but_detect_mismatches(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = audit.all_results(directory)
            self.assertFalse(result["ok"])
            self.assertEqual(len(result["paced"]["missing"]), 4)
            for host in audit.HOSTS:
                for version in audit.VERSIONS:
                    data = paced_receipt(version == "old")
                    if host == "linux":
                        data["trials"][0]["input_sha256"] = "b" * 64
                    write_receipt(directory, f"paced-{version}-{host}", data)
                    for suite in audit.SUITES:
                        write_receipt(
                            directory, f"{suite}-{version}-{host}", holdout_receipt()
                        )
            self.assertTrue(audit.all_results(directory)["ok"])

            data = paced_receipt(False)
            data["whisper_sha256"] = "f" * 64
            write_receipt(directory, "paced-new-windows", data)
            data = paced_receipt(False)
            data["trials"][0]["input_sha256"] = "c" * 64
            write_receipt(directory, "paced-new-linux", data)
            result = audit.all_results(directory)
            self.assertFalse(result["ok"])
            self.assertEqual(result["paced"]["paired_hosts"], [])
            self.assertIn("model hash mismatch", result["paced"]["invalid"]["windows"])
            self.assertIn("paced input mismatch", result["paced"]["invalid"]["linux"])


if __name__ == "__main__":
    unittest.main()
