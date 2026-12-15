import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eval import audit_generalization as generalization


class GeneralizationAuditTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.saved = generalization.ROOT / generalization.EVIDENCE
        self.evidence = self.root / generalization.EVIDENCE
        self.evidence.mkdir(parents=True)

    def copy_evidence(self, *names):
        for name in names:
            shutil.copyfile(self.saved / name, self.evidence / name)

    def run_audit(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", "-S", str(Path(generalization.__file__)), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertTrue(result.stdout, result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_default_audit_includes_all_six_final_reports(self):
        code, result = self.run_audit()
        self.assertEqual(code, 0, result["failures"])
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["reports"]), 2)
        self.assertEqual(
            set(result["proofs"]),
            {
                (generalization.EVIDENCE / f"{kind}-{platform}.json").as_posix()
                for kind in ("room", "gguf", "cost")
                for platform in ("linux", "windows")
            },
        )
        cost = result["proofs"][
            (generalization.EVIDENCE / "cost-linux.json").as_posix()
        ]
        saved = json.loads((self.saved / "cost-linux.json").read_bytes())
        for mode in ("baseline", "current"):
            samples = saved[mode]["first_frame_worker_ms"]
            self.assertEqual(
                cost[mode],
                {"median_ms": statistics.median(samples), "max_ms": max(samples)},
            )

    def test_bad_proofs_report_the_invalid_file(self):
        for name, keys, value, message in (
            ("room-linux.json", (0, "hardware"), 0, "expected simulated"),
            (
                "room-linux.json",
                (1, "revocation_clears_suggestions"),
                1,
                "revocation_clears_suggestions",
            ),
            (
                "room-windows.json",
                (2, "browser"),
                "Chromium",
                "expected simulated Edge",
            ),
            ("gguf-linux.json", ("trials", 1, "rate"), 16000, "matching sample rate"),
            ("gguf-linux.json", ("trials", 0, "poll_ms"), -50, "invalid poll_ms"),
            (
                "gguf-windows.json",
                ("trials", 1, "onset_to_observed_abort_ms"),
                -1,
                "invalid onset_to_observed_abort_ms",
            ),
            ("gguf-windows.json", ("trials", 0, "one_new_turn"), False, "one_new_turn"),
            ("cost-linux.json", ("boundaries", 0), "disarm", "alternating"),
            (
                "cost-linux.json",
                ("baseline", "first_frame_worker_ms", 0),
                True,
                "invalid first-frame worker samples",
            ),
            ("cost-windows.json", ("current", "median_ms"), -1, "summary disagrees"),
        ):
            with self.subTest(name=name, keys=keys):
                report = json.loads((self.saved / name).read_bytes())
                field = report
                for key in keys[:-1]:
                    field = field[key]
                field[keys[-1]] = value
                path = self.evidence / name
                path.write_text(json.dumps(report), encoding="utf-8")
                proofs, failures = generalization.audit_proofs(self.root)
                relative = path.relative_to(self.root).as_posix()
                self.assertEqual(proofs, {})
                self.assertIn(message, failures[relative])
                path.unlink()

    def test_cost_rejects_no_improvement_even_when_summary_matches(self):
        report = json.loads((self.saved / "cost-windows.json").read_bytes())
        report["current"] = report["baseline"]
        with self.assertRaisesRegex(ValueError, "must be lower than baseline"):
            generalization.audit_cost(report)

    def test_missing_final_proof_fails_for_default_root(self):
        self.copy_evidence("cost-linux.json")
        with patch.object(generalization, "ROOT", self.root):
            proofs, failures = generalization.audit_proofs(self.root)
        path = (generalization.EVIDENCE / "cost-windows.json").as_posix()
        self.assertEqual(failures[path], "evidence file is missing")
        self.assertEqual(len(failures), 5)
        self.assertEqual(len(proofs), 1)

    def test_custom_root_can_have_pairs_without_proofs(self):
        self.copy_evidence(
            "baseline-linux.json", "current-linux.json", "strict-linux.json"
        )
        code, result = self.run_audit("--root", str(self.root))
        self.assertEqual(code, 0, result["failures"])
        self.assertEqual(len(result["reports"]), 1)
        self.assertEqual(result["proofs"], {})

        path = self.evidence / "room-linux.json"
        path.write_text("{}", encoding="utf-8")
        code, result = self.run_audit("--root", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn(path.relative_to(self.root).as_posix(), result["failures"])

        baseline, current, strict = (
            str(self.evidence / f"{name}-linux.json")
            for name in ("baseline", "current", "strict")
        )
        for args in (
            ("--pair", baseline, current),
            ("--strict-pair", baseline, current, strict),
        ):
            with self.subTest(args=args):
                code, result = self.run_audit("--root", str(self.root), *args)
                self.assertEqual(code, 0, result["failures"])
                self.assertEqual(len(result["reports"]), 1)
                self.assertNotIn("proofs", result)
