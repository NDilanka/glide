"""Regressions for the saved question-draft receipts."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_question_drafts as audit


def _receipt(kind):
    return json.loads(
        (audit.EVIDENCE / f"parakeet-{kind}-linux.json").read_text(encoding="utf-8-sig")
    )


class QuestionDraftAuditTests(unittest.TestCase):
    def test_current_evidence_reports_the_question_and_control_denominators(self):
        result = audit.audit()
        self.assertTrue(result["ok"], result["failures"])
        reports = result["reports"]
        self.assertTrue(reports["questions"]["aggregate_only"])
        self.assertEqual(
            reports["questions"]["questions"],
            {
                "trials": 61,
                "exact_drafts": 52,
                "wrong_drafts": 4,
                "control_drafts": 0,
                "abstentions": 5,
                "automatic_answers": 0,
            },
        )
        controls = reports["questions"]["controls"]
        self.assertEqual(controls["trials"], 32)
        self.assertEqual(controls["abstentions"], 32)
        self.assertEqual(controls["control_drafts"], 0)
        self.assertEqual(reports["paced"]["exact_drafts"], 3)
        self.assertTrue(reports["browser"]["spoken_draft_required_explicit_submit"])

    def test_rejects_bad_denominator_outcome_sums_and_fingerprints(self):
        for partition, key, value, reason in (
            (None, "trials", 8, "trial or onset"),
            ("manual_review", "wrong", 1, "partition"),
            ("manual_review", "wrong", False, "partition"),
            (None, "onsets", 8, "decodes and onsets"),
        ):
            with self.subTest(key=key, value=value):
                data = _receipt("questions")
                row = data["cohorts"]["noise44"]["groups"]["questions"]
                target = row if partition is None else row[partition]
                target[key] = value
                with self.assertRaisesRegex(ValueError, reason):
                    audit.questions(data)
        data = _receipt("questions")
        data["model_sha256"]["tokens.txt"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "offline question configuration"):
            audit.questions(data)

    def test_rejects_any_automatic_answer_or_unreviewed_browser_submission(self):
        data = _receipt("questions")
        scores = data["cohorts"]["frozen16"]["groups"]["controls"]["automatic"]
        scores["rejected"] -= 1
        scores["false_accept"] += 1
        with self.assertRaisesRegex(ValueError, "automatic answer"):
            audit.questions(data)

        paced = _receipt("paced")
        paced["trials"][0].update(followup="exact", draft_exact=None)
        with self.assertRaisesRegex(ValueError, "automatic answer"):
            audit.paced(paced)

        browser = _receipt("browser")
        browser["spoken_draft_required_explicit_submit"] = False
        with self.assertRaisesRegex(ValueError, "explicit submission"):
            audit.browser(browser)

    def test_rejects_duplicate_paced_inputs_and_invalid_timings(self):
        paced = _receipt("paced")
        paced["trials"][1]["pcm_sha256"] = paced["trials"][0]["pcm_sha256"]
        with self.assertRaisesRegex(ValueError, "repeated paced clip"):
            audit.paced(paced)
        paced = _receipt("paced")
        paced["trials"][1]["yield_to_decision_ms"] = -1
        with self.assertRaisesRegex(ValueError, "timing or score"):
            audit.paced(paced)

    def test_retains_wrong_drafts_missed_turns_and_control_drafts(self):
        paced = _receipt("paced")
        paced["trials"][0].update(draft_exact=False, direct_exact=False)
        paced["trials"][1].update(
            followup="no_followup", draft_exact=None, yield_to_decision_ms=None
        )
        del paced["trials"][1]["direct_exact"]
        result = audit.paced(paced)
        self.assertEqual(
            [result[key] for key in ("exact_drafts", "wrong_drafts", "abstentions")],
            [1, 1, 1],
        )

        data = _receipt("questions")
        manual = data["cohorts"]["generalization44"]["groups"]["controls"][
            "manual_review"
        ]
        manual.update(offered=1, none=11)
        controls = audit.questions(data)["controls"]
        self.assertEqual((controls["control_drafts"], controls["abstentions"]), (1, 31))

    def test_separates_missing_receipts_from_malformed_receipts(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "parakeet-paced-linux.json").write_text(
                '{"trials":"unknown text"}', encoding="utf-8"
            )
            (directory / "parakeet-browser-linux.json").write_text(
                json.dumps(_receipt("browser")), encoding="utf-8"
            )
            result = audit.audit(directory)
            self.assertFalse(result["ok"])
            self.assertEqual(set(result["reports"]), {"browser"})
            self.assertEqual(
                result["failures"], {"questions": "missing", "paced": "invalid"}
            )
            self.assertNotIn("unknown text", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
