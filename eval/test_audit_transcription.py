import json
import shutil
import tempfile
import unittest
from pathlib import Path

from eval import audit_transcription as transcription


def fixture():
    path = transcription.ROOT / transcription.EVIDENCE / "paired-linux.json"
    return json.loads(path.read_text(encoding="utf-8"))


def unpaired_fixture(verifier):
    data = fixture()
    del data["baseline_sha256"]
    data["verifier"] = verifier
    for row in data["trials"]:
        del row["baseline"]
    for group in data["summary"].values():
        del group["baseline"]
    return data


class TranscriptionAuditTests(unittest.TestCase):
    def test_saved_reports_are_consistent_and_distinguish_pcm(self):
        result = transcription.audit()
        self.assertTrue(result["ok"], result["failures"])
        pcm = result["cross_platform_pcm"]
        self.assertFalse(pcm["same_fixture_sha256"])
        self.assertTrue(pcm["differing_pcm_trials"])
        self.assertEqual(
            pcm["matching_pcm_trials"] + len(pcm["differing_pcm_trials"]),
            len(transcription.corpus("all")),
        )

    def test_report_rejects_changes_to_baseline_metadata_labels_and_totals(self):
        for path, value, message in (
            (("baseline_sha256",), "0" * 64, "baseline SHA-256"),
            (("trials", 0, "phrase"), "changed phrase", "metadata"),
            (
                ("trials", 0, "current", "transcript"),
                "different words",
                "status should",
            ),
            (("summary", "original_questions", "onsets"), 0, "summary disagrees"),
        ):
            with self.subTest(path=path):
                data = fixture()
                field = data
                for key in path[:-1]:
                    field = field[key]
                field[path[-1]] = value
                with self.assertRaisesRegex(ValueError, message):
                    transcription.audit_report(data, "Linux")

    def test_optional_replays_require_same_platform_pcm(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / transcription.EVIDENCE
            evidence.mkdir(parents=True)
            for path in (transcription.ROOT / transcription.EVIDENCE).glob(
                "paired-*.json"
            ):
                shutil.copyfile(path, evidence / path.name)
            self.assertTrue(transcription.audit(root)["ok"])

            for kind, verifier in (
                ("single", None),
                ("verified", "test-verifier"),
                ("whisper", transcription.WHISPER_VERIFIER),
            ):
                with self.subTest(kind=kind):
                    data = unpaired_fixture(verifier)
                    path = evidence / f"{kind}-linux.json"
                    name = path.relative_to(root).as_posix()
                    path.write_text(json.dumps(data), encoding="utf-8")
                    result = transcription.audit(root)
                    self.assertTrue(result["ok"], result["failures"])
                    self.assertIn(name, result["reports"])

                    data["trials"][0]["pcm_sha256"] = "0" * 64
                    path.write_text(json.dumps(data), encoding="utf-8")
                    result = transcription.audit(root)
                    self.assertFalse(result["ok"])
                    self.assertIn("pcm_sha256 differs", result["failures"][name])
                    path.unlink()

    def test_crosscheck_requires_explicit_mode_and_known_verifier(self):
        data = unpaired_fixture(transcription.WHISPER_VERIFIER)
        with self.assertRaisesRegex(ValueError, "mode"):
            transcription.audit_report(data, "Linux", kind="crosscheck")
        data["cross_check"] = True
        transcription.audit_report(data, "Linux", kind="crosscheck")
        with self.assertRaisesRegex(ValueError, "mode"):
            transcription.audit_report(data, "Linux", kind="whisper")
        data["verifier"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "verifier"):
            transcription.audit_report(data, "Linux", kind="crosscheck")

    def test_whisper_counts_drafts_separately_from_outcomes(self):
        data = unpaired_fixture(transcription.WHISPER_VERIFIER)
        rejected = [
            row for row in data["trials"] if row["current"]["status"] == "rejected"
        ]
        exact, mismatch = [row for row in rejected if row["expected"] is not None][:2]
        control = next(row for row in rejected if row["expected"] is None)
        exact["current"]["suggestion"] = exact["expected"]
        mismatch["current"]["suggestion"] = "where did the report go"
        control["current"]["suggestion"] = "where is the menu"
        data["trials"][-1]["current"]["suggestion"] = None

        report = transcription.audit_report(data, "Linux", kind="whisper")
        self.assertEqual(report["summary"], data["summary"])
        self.assertEqual(
            report["suggestions"], {"exact": 1, "mismatch": 1, "control": 1}
        )

        for row, suggestion in (
            (exact, "please send the invoice"),
            (exact, 1),
            (data["trials"][0], "where is the menu"),
            (data["trials"][-1], "where is the menu"),
        ):
            with self.subTest(trial=row["id"], suggestion=suggestion):
                old = row["current"].get("suggestion")
                row["current"]["suggestion"] = suggestion
                with self.assertRaisesRegex(
                    ValueError, "suggestion must be a question"
                ):
                    transcription.audit_report(data, "Linux", kind="whisper")
                row["current"]["suggestion"] = old

    def test_suggestions_cannot_appear_in_other_replays_or_baseline(self):
        data = unpaired_fixture(None)
        data["trials"][0]["current"]["suggestion"] = None
        with self.assertRaisesRegex(ValueError, "current: fields"):
            transcription.audit_report(data, "Linux", kind="single")
        data = fixture()
        data["verifier"] = transcription.WHISPER_VERIFIER
        data["trials"][0]["baseline"]["suggestion"] = None
        with self.assertRaisesRegex(ValueError, "baseline: fields"):
            transcription.audit_report(data, "Linux", kind="whisper")

    def test_paced_drafts_are_separate_and_stage_times_fit_the_worker_interval(self):
        path = transcription.ROOT / "evidence/generalization/paced-linux.json"
        data = json.loads(path.read_text())
        result = transcription.audit_paced(data, "Linux", 44100)
        self.assertEqual((result["automatic_exact"], result["drafts_exact"]), (2, 1))
        row = data["trials"][0]
        row["stage_max_ms"]["commands"] = row["max_worker_ms"] + 1
        with self.assertRaisesRegex(ValueError, "paced trial"):
            transcription.audit_paced(data, "Linux", 44100)

    def test_stage_timing_receipt_requires_every_counter_and_consistent_gaps(self):
        path = (
            transcription.ROOT
            / transcription.EVIDENCE
            / "attended-crosscheck-windows.json"
        )
        data = json.loads(path.read_text())
        data["version"] = 4
        with self.assertRaises(ValueError):
            transcription.audit_attended(data)
        for row in data["trials"]:
            row.update(
                max_echo_ms=5,
                max_generation_setup_ms=8,
                max_commands_ms=15,
                max_conversation_ms=1,
            )
        self.assertEqual(transcription.audit_attended(data)["gaps"], 5)
        data["trials"][0]["queue_full_gaps"] = 0
        with self.assertRaises(ValueError):
            transcription.audit_attended(data)

    def test_v6_boundary_scores_are_consistent_and_privacy_bounded(self):
        path = (
            transcription.ROOT / transcription.EVIDENCE / "attended-direct-windows.json"
        )
        data = json.loads(path.read_text())
        data.update(version=6, direct_model="base.en")
        for row, label in zip(
            data["trials"], ("exact", "leading", "other"), strict=True
        ):
            row["direct_boundary_omission"] = label
            row["direct_exact"] = label == "exact"
        summary = transcription.audit_attended(data)
        self.assertEqual(summary["direct_model"], "base.en")
        self.assertEqual(summary["direct_boundary_omission"]["leading"], 1)
        with self.assertRaises(ValueError):
            transcription.audit_attended(dict(data, direct_model="private-path"))
        for invalid in ("trailing", "private words", None):
            data["trials"][0]["direct_boundary_omission"] = invalid
            with self.assertRaises(ValueError):
                transcription.audit_attended(data)

    def test_direct_check_cannot_mix_decoder_modes_or_retain_words(self):
        path = (
            transcription.ROOT
            / transcription.EVIDENCE
            / "attended-crosscheck-windows.json"
        )
        data = json.loads(path.read_text())
        data.update(version=5, direct_questions=True, cross_check=False)
        for row in data["trials"]:
            row.update(
                max_echo_ms=0,
                max_commands_ms=20,
                max_conversation_ms=2,
                max_generation_setup_ms=1,
            )
            if "primary_exact" in row:
                del (
                    row["primary_exact"],
                    row["primary_confident"],
                    row["verifier_exact"],
                )
                row["direct_exact"] = False
        result = transcription.audit_attended(data)
        self.assertEqual(result["direct_exact"], {"measured": 1, "true": 0})
        self.assertFalse(result["passed"])
        with self.assertRaises(ValueError):
            transcription.audit_attended(dict(data, cross_check=True))
        for field in ("primary_exact", "transcript"):
            data["trials"][1][field] = False
            with self.assertRaises(ValueError):
                transcription.audit_attended(data)
            del data["trials"][1][field]

    def test_drafts_never_count_as_automatic_accepts(self):
        path = transcription.ROOT / transcription.EVIDENCE / "attended-windows.json"
        data = json.loads(path.read_text())
        data.update(version=3, cross_check=True)
        for row in data["trials"]:
            row["draft_exact"] = True if row["unheard"] else None
        result = transcription.audit_attended(data)
        self.assertEqual((result["exact"], result["exact_drafts"]), (1, 2))
        self.assertFalse(result["passed"])
        data["trials"][0]["draft_exact"] = True
        with self.assertRaisesRegex(ValueError, "draft score"):
            transcription.audit_attended(data)

    def test_attended_scoring_separates_cutoffs_and_matches(self):
        path = transcription.ROOT / transcription.EVIDENCE / "attended-windows.json"
        data = json.loads(path.read_text())
        summary = transcription.audit_attended(data)
        self.assertEqual(
            (summary["yielded"], summary["heard_quiet"], summary["exact"]), (3, 3, 1)
        )
        self.assertFalse(summary["passed"])
        data["trials"][1]["matched_exact"] = True
        with self.assertRaises(ValueError):
            transcription.audit_attended(data)
        data["trials"][1]["matched_exact"] = False
        data["trials"][1]["transcript"] = "must not be retained"
        with self.assertRaises(ValueError):
            transcription.audit_attended(data)
