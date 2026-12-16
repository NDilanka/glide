"""Exercise the paired eSpeak audit without TTS, ASR, or model assets."""

import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_voice_transfer as voice
from eval.audit_steering import read_json


def _receipt(mode):
    return read_json(
        (voice.EVIDENCE / voice.RECEIPTS[mode]).read_text(encoding="utf-8-sig")
    )


class VoiceTransferAuditTests(unittest.TestCase):
    def test_existing_receipts_reconcile_case_changes_without_a_parity_gate(self):
        result = voice.audit()
        self.assertTrue(result["ok"])
        comparison = result["comparison"]
        self.assertFalse(comparison["parity_evaluated"])
        old, new, changes = (
            comparison[key] for key in ("baseline", "paired", "changes")
        )
        expected_positives = sum(bool(case[-1]) for case in voice.panel.CASES) * len(
            voice.panel.VOICES
        )
        gains = len(changes["correct_final_gains"])
        losses = len(changes["correct_final_losses"])
        self.assertEqual(
            new["summary"]["correct_final"] - old["summary"]["correct_final"],
            gains - losses,
        )
        self.assertEqual(
            changes["both_correct"] + changes["neither_correct"] + gains + losses,
            expected_positives,
        )
        self.assertEqual(
            old["summary"]["clips"], len(voice.panel.CASES) * len(voice.panel.VOICES)
        )
        report = json.dumps(result)
        for label in voice.panel.LABELS:
            self.assertNotIn(label, report)

    def test_input_model_and_added_asset_mismatches_are_rejected(self):
        baseline = _receipt("baseline")
        for key in (*voice.MODEL_AND_INPUT, "espeak"):
            with self.subTest(key=key):
                paired = _receipt("paired")
                paired[key] = (
                    "eSpeak NG text-to-speech: 1.52" if key == "espeak" else "0" * 64
                )
                with self.assertRaisesRegex(ValueError, "identity"):
                    voice.compare(baseline, paired)
        paired = _receipt("paired")
        paired["parakeet_assets"]["tokens.txt"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "Parakeet assets"):
            voice.compare(baseline, paired)

    def test_modifying_paired_case_order_and_group_counts_is_rejected(self):
        baseline = _receipt("baseline")
        paired = _receipt("paired")
        paired["rows"][0], paired["rows"][1] = paired["rows"][1], paired["rows"][0]
        with self.assertRaisesRegex(ValueError, "case order"):
            voice.compare(baseline, paired)
        paired = _receipt("paired")
        next(iter(paired["by_voice"].values()))["correct_final"] += 1
        with self.assertRaisesRegex(ValueError, "by_voice counts differ"):
            voice.compare(baseline, paired)

    def test_coherently_recorded_control_failure_is_reported(self):
        paired = _receipt("paired")
        row = next(row for row in paired["rows"] if row["control_abstained"])
        for key, value in {
            "control_abstained": 0,
            "control_final": 1,
            "wrong_final": 1,
            "early_final": 1,
        }.items():
            change = value - row[key]
            row[key] = value
            for totals in (
                paired["summary"],
                paired["by_voice"][row["voice"]],
                paired["by_kind"][row["kind"]],
            ):
                totals[key] += change
        result = voice.compare(_receipt("baseline"), paired)
        safety = result["paired"]["safety"]
        self.assertFalse(safety["no_wrong_or_early_decisions"])
        self.assertEqual(safety["wrong_final"], 1)
        self.assertEqual(safety["control_final"], 1)
        self.assertEqual(safety["early_final"], 1)

    def test_reports_missing_paired_receipt(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            filename = voice.RECEIPTS["baseline"]
            shutil.copyfile(voice.EVIDENCE / filename, directory / filename)
            result = voice.audit(directory)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], [voice.RECEIPTS["paired"]])
        self.assertEqual(result["invalid"], {})


if __name__ == "__main__":
    unittest.main()
