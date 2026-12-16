"""Validate coverage, host selection and malformed receipt handling offline."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_review_host as audit


class ReviewHostAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def _audit(self, *, host="linux", group="all"):
        return audit.audit(self.directory, host=host, group=group)

    def test_groups_use_the_full_matrix_and_only_fixed_names(self):
        reports = {}
        for group, expected in (
            ("files", 6),
            ("timing", 2),
            ("interaction", 16),
            ("all", 18),
        ):
            with self.subTest(group=group):
                receipt = self._audit(group=group)
                self.assertFalse(receipt["ok"])
                self.assertEqual(receipt["group"], group)
                row = receipt["hosts"]["linux"]
                self.assertEqual(row["expected"], expected)
                self.assertEqual(row["validated"], 0)
                self.assertEqual(len(row["missing"]), expected)
                self.assertEqual(row["invalid"], [])
                reports[group] = set(row["missing"])
        self.assertEqual(reports["timing"], {"preview-linux.json", "paced-linux.json"})
        self.assertEqual(
            reports["files"],
            {
                "downloads-linux.json",
                "pointer-linux.json",
                "portable-linux.json",
                "pause-linux.json",
                "selected-linux.json",
                "guidance-linux.json",
            },
        )
        self.assertLess(reports["files"], reports["interaction"])
        self.assertEqual(reports["timing"] | reports["interaction"], reports["all"])
        self.assertIn("paired-guard-linux.json", reports["interaction"])
        self.assertNotIn("paired-review-linux.json", reports["interaction"])

    def test_receipts_are_validated_and_failure_text_is_private(self):
        guard = "paired-guard-linux.json"
        data = json.loads((audit.EVIDENCE / guard).read_text(encoding="utf-8-sig"))
        (self.directory / guard).write_text(json.dumps(data), encoding="utf-8")
        (self.directory / "choices-linux.json").write_bytes(
            b'{"synthetic":true,"unexpected":"unknown-private-text"}'
        )
        (self.directory / "typed-repair-linux.json").write_bytes(
            b'{"synthetic":true,"synthetic":true}'
        )
        (self.directory / "manual-linux.json").write_bytes(b"\xff")

        result = self._audit(group="interaction")
        row = result["hosts"]["linux"]
        self.assertFalse(result["ok"])
        self.assertEqual(row["validated"], 1)
        self.assertEqual(len(row["missing"]), 12)
        self.assertEqual(
            set(row["invalid"]),
            {"choices-linux.json", "typed-repair-linux.json", "manual-linux.json"},
        )
        self.assertNotIn("unknown-private-text", json.dumps(result))

        data["approved_clicks"] = 2
        (self.directory / guard).write_text(json.dumps(data), encoding="utf-8")
        row = self._audit(group="interaction")["hosts"]["linux"]
        self.assertEqual(row["validated"], 0)
        self.assertIn(guard, row["invalid"])

    def test_preview_uses_the_receipt_host_and_both_reports_are_independent(self):
        preview = (audit.EVIDENCE / "preview-linux.json").read_bytes()
        (self.directory / "preview-linux.json").write_bytes(preview)
        (self.directory / "preview-windows.json").write_bytes(preview)

        hosts = self._audit(host="both", group="timing")["hosts"]
        self.assertEqual(
            hosts["linux"],
            {
                "expected": 2,
                "validated": 1,
                "missing": ["paced-linux.json"],
                "invalid": [],
            },
        )
        self.assertEqual(
            hosts["windows"],
            {
                "expected": 2,
                "validated": 0,
                "missing": ["paced-windows.json"],
                "invalid": ["preview-windows.json"],
            },
        )
        data = json.loads(preview.decode("utf-8-sig"))
        data["platform"] = "win32"
        (self.directory / "preview-windows.json").write_text(
            json.dumps(data), encoding="utf-8"
        )
        windows = self._audit(host="windows", group="timing")["hosts"]["windows"]
        self.assertEqual(windows["validated"], 1)
        self.assertEqual(windows["invalid"], [])

    def test_standalone_cli_reports_status_from_another_directory(self):
        command = [
            sys.executable,
            "-B",
            "-S",
            str(Path(audit.__file__).resolve()),
            "--host",
            "linux",
            "--group",
            "files",
        ]
        result = subprocess.run(
            command, cwd=self.directory, capture_output=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["hosts"]["linux"]["validated"], 6)

        result = subprocess.run(
            [*command, "--directory", str(self.directory)],
            cwd=self.directory,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["hosts"]["linux"]["missing"]), 6)


if __name__ == "__main__":
    unittest.main()
