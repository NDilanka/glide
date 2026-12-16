import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from eval import audit_direct_questions as direct
from voice.check_generalization import score, summarize_group
from voice.question_verifier import _WHISPER_SHA256


def fixture(platform):
    suffix = platform.lower()
    path = direct.ROOT / direct.EVIDENCE / f"paired-{suffix}.json"
    paired = json.loads(path.read_bytes())
    source = (direct.ROOT / "voice/direct_question.py").read_bytes()
    source = source.replace(b"\r\n", b"\n")
    if platform == "Windows":
        source = source.replace(b"\n", b"\r\n")
    rows = [
        {
            **{
                key: value
                for key, value in row.items()
                if key not in ("current", "baseline")
            },
            "result": score(row["current"], row["expected"]),
        }
        for row in paired["trials"]
    ]
    questions = [row for row in rows if row["category"] == "question"]
    return paired, {
        "decoder": "DirectQuestion",
        "decoder_sha256": hashlib.sha256(source).hexdigest(),
        "platform": platform,
        "synthetic": True,
        "verifier": "ggml-base.en-q5_1.bin",
        "verifier_sha256": _WHISPER_SHA256,
        **{field: paired[field] for field in direct.REPLAY_FIELDS},
        "summary": {
            "questions": summarize_group(questions),
            "original_questions": summarize_group(questions[:16]),
            "holdout_questions": summarize_group(questions[16:]),
            "controls": summarize_group(rows[40:]),
        },
        "trials": rows,
    }


class DirectQuestionAuditTests(unittest.TestCase):
    def test_pinned_whisper_receipts_remain_distinct_from_new_decoder(self):
        observed = direct.audit()
        self.assertEqual(observed["failures"], {})
        for platform in ("linux", "windows"):
            key = (direct.EVIDENCE / f"direct-{platform}.json").as_posix()
            self.assertEqual(observed["reports"][key]["decoder_source"], "70ed618")
            self.assertEqual(
                observed["reports"][key]["decoder_sha256"],
                direct.WHISPER_DECODER_70ED618,
            )
        self.assertNotIn(
            direct.WHISPER_DECODER_70ED618, direct.current_decoder_hashes()
        )
        self.assertNotIn(direct.INITIAL_DECODER_SHA256, direct.replay_decoder_hashes())

    def test_noise_rejects_answer_without_decoding_or_duplicate_draft(self):
        path = direct.ROOT / direct.general.EVIDENCE / "noise-direct-linux.json"
        data = json.loads(path.read_bytes())
        direct.audit_noise(data, "Linux")
        row = data["trials"][0]
        row.update(automatic_exact=True, draft_exact=None, decoded=False)
        with self.assertRaises(ValueError):
            direct.audit_noise(data, "Linux")
        row.update(decoded=True, draft_exact=False)
        with self.assertRaises(ValueError):
            direct.audit_noise(data, "Linux")

    def test_model_comparison_requires_matching_audio_and_measured_delay(self):
        path = direct.ROOT / direct.general.EVIDENCE / "paced-small-linux.json"
        data = json.loads(path.read_bytes())
        direct.audit_extra(direct.ROOT, "Linux", "paced-small", data)
        for field, value in (("pcm_sha256", "f" * 64), ("yield_to_decision_ms", -1)):
            changed = json.loads(path.read_bytes())
            changed["trials"][0][field] = value
            with self.assertRaises(ValueError):
                direct.audit_extra(direct.ROOT, "Linux", "paced-small", changed)

    def test_no_site_cli_checks_both_platforms_and_optional_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / direct.EVIDENCE
            evidence.mkdir(parents=True)
            for platform in direct.PLATFORMS:
                suffix = platform.lower()
                name = f"paired-{suffix}.json"
                shutil.copyfile(direct.ROOT / direct.EVIDENCE / name, evidence / name)
                _, report = fixture(platform)
                (evidence / f"direct-{suffix}.json").write_text(
                    json.dumps(report), encoding="utf-8-sig"
                )
            _, initial = fixture("Linux")
            initial["decoder_sha256"] = direct.INITIAL_DECODER_SHA256
            archive = evidence / "direct-initial-linux.json"
            archive.write_text(json.dumps(initial), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-S", direct.__file__, "--root", str(root)],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            audit = json.loads(result.stdout)
            self.assertTrue(audit["ok"])
            self.assertEqual(
                set(audit["reports"]),
                {
                    (direct.EVIDENCE / name).as_posix()
                    for name in (
                        "direct-linux.json",
                        "direct-windows.json",
                        "direct-initial-linux.json",
                    )
                },
            )

            initial["decoder_sha256"] = "0" * 64
            archive.write_text(json.dumps(initial), encoding="utf-8")
            (evidence / "direct-windows.json").unlink()
            failures = direct.audit(root)["failures"]
            self.assertIn(
                "decoder SHA-256", failures[archive.relative_to(root).as_posix()]
            )
            self.assertEqual(
                failures[(direct.EVIDENCE / "direct-windows.json").as_posix()],
                "evidence file is missing",
            )

    def test_rejects_mismatched_labels_digests_timings_and_scores(self):
        for path, replacement, message in (
            (("decoder_sha256",), "0" * 64, "decoder SHA-256"),
            (("verifier_sha256",), "0" * 64, "verifier"),
            (("fixtures_sha256",), "0" * 64, "fixtures_sha256"),
            (("trials", 0, "pcm_sha256"), "0" * 64, "pcm_sha256"),
            (("trials", 0, "expected"), "changed", "metadata"),
            (("trials", 0, "onset_audio_ms"), 600.0, "onset_audio_ms"),
            (("trials", 0, "result", "decision_from_onset_ms"), 801, "decoder timings"),
            (
                ("trials", 0, "result", "decision_from_onset_ms"),
                8050,
                "decision timing",
            ),
            (("trials", 0, "result", "max_decoder_call_ms"), -1, "decoder timings"),
            (("trials", 0, "result", "status"), "mismatch", "status"),
            (("trials", 0, "result", "automatic"), "accepted_wrong", "scores"),
            (("trials", 0, "result", "manual_review"), "exact", "scores"),
            (("summary", "controls", "median_decision_from_onset_ms"), 0, "summary"),
        ):
            with self.subTest(path=path, replacement=replacement):
                paired, report = fixture("Linux")
                value = report
                for part in path[:-1]:
                    value = value[part]
                value[path[-1]] = replacement
                with self.assertRaisesRegex(ValueError, message):
                    direct.audit_report(report, paired, direct.current_decoder_hashes())

    def test_drafts_are_scored_without_changing_automatic_outcomes(self):
        paired, report = fixture("Linux")
        rows = report["trials"]
        control = next(row for row in rows if row["id"] == "control-01")
        control["result"].update(
            suggestion="where is the menu",
            manual_review="offered",
        )
        report["summary"]["controls"]["manual_review"] = {"none": 19, "offered": 1}
        source_hashes = direct.current_decoder_hashes()
        result = direct.audit_report(report, paired, source_hashes)
        self.assertEqual(result["summary"]["controls"]["automatic"], {"rejected": 20})
        self.assertEqual(result["summary"]["controls"]["manual_review"]["offered"], 1)

        control["result"]["manual_review"] = "exact"
        with self.assertRaisesRegex(ValueError, "scores"):
            direct.audit_report(report, paired, source_hashes)
        control["result"].update(manual_review="offered", decision_from_onset_ms=None)
        with self.assertRaisesRegex(ValueError, "draft requires text and a decision"):
            direct.audit_report(report, paired, source_hashes)

    def test_rejects_other_platform_pcm_even_with_matching_aggregate_digest(self):
        paired_linux, _ = fixture("Linux")
        _, windows = fixture("Windows")
        windows.update(
            platform="Linux", fixtures_sha256=paired_linux["fixtures_sha256"]
        )
        with self.assertRaisesRegex(ValueError, "original-01: pcm_sha256"):
            direct.audit_report(windows, paired_linux, direct.current_decoder_hashes())


if __name__ == "__main__":
    unittest.main()
