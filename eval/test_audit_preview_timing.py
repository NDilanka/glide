"""Receipt-validation regressions using the checked-in preview sweep."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_preview_timing as audit


def _receipt():
    return json.loads(
        (audit.EVIDENCE / "preview-linux.json").read_text(encoding="utf-8-sig")
    )


class PreviewTimingAuditTests(unittest.TestCase):
    def test_recomputes_scene_counts_for_the_existing_receipt(self):
        result = audit.audit(hosts=("linux",))
        self.assertTrue(result["ok"])
        validated = result["validated"]["linux"]
        self.assertEqual(validated["offsets_ms"], list(range(0, 50, 5)))
        self.assertEqual(validated["label_counts"], {"journal": 2, "expanded": 4})
        self.assertEqual(sum(row["trials"] for row in validated["summary"]), 40)
        self.assertEqual(
            [row["ordered_dual_previews"] for row in validated["summary"]],
            [10, None, 10, None],
        )

    def test_rejects_changed_summary_and_row_identities(self):
        for key, value, reason in (
            ("offset_ms", 5, "duplicate"),
            ("offset_ms", 7, "scene, case or offset"),
            ("label_count", 4, "label count"),
            ("clip_sha256", "0" * 64, "clip identity"),
            ("input_sha256", "0" * 64, "shifted input changes"),
        ):
            with self.subTest(key=key, value=value):
                data = _receipt()
                data["trials"][0][key] = value
                with self.assertRaisesRegex(ValueError, reason):
                    audit.preview(data, "linux")

        data = _receipt()
        data["summary"][0]["trials_with_wrong_preview"] = False
        with self.assertRaisesRegex(ValueError, "summary differs"):
            audit.preview(data, "linux")
        data = _receipt()
        data["trials"].pop()
        with self.assertRaisesRegex(ValueError, "trial count"):
            audit.preview(data, "linux")

    def test_rejects_impossible_packet_and_preview_timings(self):
        for key, value, reason in (
            ("speech_onset_ms", 8000, "endpoint packet"),
            ("endpoint_ms", 3751, "endpoint packet"),
            ("first_target_preview_at_ms", 1350, "predates agreement"),
            ("first_target_visible_ms", 2150, "durations overlap"),
            ("final_target_visible_ms", 951, "agreement timing"),
            ("first_target_preview", False, "first preview flag"),
            ("dual_preview_in_order", False, "order conflicts"),
        ):
            with self.subTest(key=key, value=value):
                data = _receipt()
                data["trials"][0][key] = value
                with self.assertRaisesRegex(ValueError, reason):
                    audit.preview(data, "linux")
        data = _receipt()
        for row in data["trials"]:
            if row["case"] == "correction" and row["offset_ms"] == 5:
                row["last_sound_ms"] += 2
        with self.assertRaisesRegex(ValueError, "sound positions"):
            audit.preview(data, "linux")

    def test_missing_windows_is_explicit_and_platform_is_checked(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            linux = directory / "preview-linux.json"
            linux.write_text(json.dumps(_receipt()), encoding="utf-8")
            result = audit.audit(directory)
            self.assertFalse(result["ok"])
            self.assertEqual(set(result["validated"]), {"linux"})
            self.assertEqual(result["missing"], ["windows"])
            windows = directory / "preview-windows.json"
            windows.write_text(linux.read_text(encoding="utf-8"), encoding="utf-8")
            result = audit.audit(directory, hosts=("windows",))
            self.assertFalse(result["ok"])
            self.assertEqual(result["missing"], [])
            self.assertIn("replay configuration", result["invalid"]["windows"])


if __name__ == "__main__":
    unittest.main()
