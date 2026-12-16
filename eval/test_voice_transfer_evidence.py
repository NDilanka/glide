"""Regression checks for the compact eSpeak baseline receipt."""

import unittest

from duplex import check_voice_transfer as panel
from eval.audit_steering import read_json
from eval.audit_voice_transfer import EVIDENCE, RECEIPTS, _decode, _validate


def _receipt():
    return read_json((EVIDENCE / RECEIPTS["baseline"]).read_text(encoding="utf-8-sig"))


class VoiceTransferEvidenceTests(unittest.TestCase):
    def test_recorded_cases_reconcile_without_audio(self):
        _validate(_receipt())

    def test_modified_totals_and_splits_are_rejected(self):
        for section in ("summary", "by_voice", "by_kind"):
            with self.subTest(section=section):
                data = _receipt()
                if section == "summary":
                    data[section]["correct_final"] += 1
                else:
                    first = next(iter(data[section].values()))
                    first[data["metric_columns"].index("clips")] += 1
                with self.assertRaisesRegex(ValueError, "counts differ"):
                    _validate(data)

    def test_reordered_opaque_cases_are_rejected(self):
        data = _receipt()
        data["cases"][0], data["cases"][1] = data["cases"][1], data["cases"][0]
        with self.assertRaisesRegex(ValueError, "case order"):
            _validate(data)

    def test_contradictory_control_score_is_rejected_even_with_a_new_digest(self):
        data = _receipt()
        columns = data["case_columns"]
        control = next(
            row for row in data["cases"] if row[columns.index("control_abstained")]
        )
        control[columns.index("control_final")] = 1
        data["case_scores_sha256"] = panel._digest(_decode(columns, data["cases"]))
        with self.assertRaisesRegex(ValueError, "scores conflict"):
            _validate(data)


if __name__ == "__main__":
    unittest.main()
