import copy
import unittest

if __package__:
    from . import audit_development as development
else:
    import audit_development as development


def fixture(relative):
    text = (development.ROOT / relative).read_text(encoding="utf-8-sig")
    if relative.endswith(".jsonl"):
        return [development.parse(line) for line in text.splitlines() if line.strip()]
    return development.parse(text)


class DevelopmentAuditTests(unittest.TestCase):
    def test_current_records_are_internally_consistent(self):
        audit = development.audit(development.ROOT, allow_pending=True)
        self.assertTrue(audit["ok"], audit["failures"])
        self.assertIn("evidence/alpha3/motion-windows.json", audit["reports"])
        self.assertIn("sim/motion/evidence-linux.json", audit["reports"])
        self.assertIn("sim/motion/evidence-predictive-linux.json", audit["reports"])

    def test_json_rejects_duplicates_and_nonfinite_numbers(self):
        for text in ('{"case":1,"case":2}', "[NaN]", "[1e999]"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                development.parse(text)

    def test_warm_summary_and_stop_flags_are_checked(self):
        data = fixture("evidence/alpha3/warm-linux.json")
        copy_data = copy.deepcopy(data)
        copy_data["median_after_first"]["cold"] += 1
        with self.assertRaisesRegex(ValueError, "medians disagree"):
            development.audit_warm(copy_data, "Linux")
        data["cancel_reaped"] = 1
        with self.assertRaisesRegex(ValueError, "Stop check failed"):
            development.audit_warm(data, "Linux")

    def test_panel_and_heading_refuse_unapproved_mutations(self):
        panel = fixture("evidence/alpha3/panel-linux.json")
        panel["files_before_approval"] = 1
        with self.assertRaisesRegex(ValueError, "file counts"):
            development.audit_panel(panel, "Linux")
        heading = fixture("evidence/alpha3/heading-windows.json")
        next(row for row in heading if row["outcome"] == "revoked")["mutations"] = 1
        with self.assertRaisesRegex(ValueError, "mutation"):
            development.audit_heading(heading)

    def test_audio_accepts_varying_challenge_results_and_checks_false_stops(self):
        rows = fixture("evidence/alpha3/audio-linux.jsonl")
        first_clap = next(row for row in rows if "challenge_misses" in row)
        hypothetical = ["long-room-tail"]
        first_clap["challenge_misses"] = hypothetical
        checked = development.audit_audio(rows)
        self.assertEqual(
            checked[first_clap["rate"]]["clap"]["challenge_misses"], hypothetical
        )
        first_clap["control_false_stops"] = ["knocks"]
        with self.assertRaisesRegex(ValueError, "control check failed"):
            development.audit_audio(rows)

    def test_motion_rejects_altered_geometry_and_false_latency(self):
        data = fixture("sim/motion/evidence-linux.json")
        row = next(row for row in data["rows"] if row["pointer_events"])
        event = row["pointer_events"][0]
        event["target"]["x"] += 1
        with self.assertRaisesRegex(ValueError, "fixture motion"):
            development.audit_motion(data, "Linux", predictive=False)
        event["target"]["x"] -= 1
        row["latency_ms"] += 1
        with self.assertRaisesRegex(ValueError, "pointer event"):
            development.audit_motion(data, "Linux", predictive=False)

    def test_motion_rejects_duplicated_cases_and_fabricated_aggregates(self):
        data = fixture("sim/motion/evidence-linux.json")
        data["summary"]["paced"]["hit"] += 1
        with self.assertRaisesRegex(ValueError, "summary disagrees"):
            development.audit_motion(data, "Linux", predictive=False)
        data["rows"].append(copy.deepcopy(data["rows"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate moving trial"):
            development.audit_motion(data, "Linux", predictive=False)

    def test_strict_capture_requires_absence_and_localization(self):
        data = fixture("evidence/alpha3/attended-strict-windows.json")
        self.assertEqual(development.audit_capture(data)["median_wait_ms"], 352)
        data["absent_refused"] = False
        with self.assertRaisesRegex(ValueError, "scope"):
            development.audit_capture(data)
        data["absent_refused"] = True
        data["hits"][0]["center_check"] = False
        with self.assertRaisesRegex(ValueError, "unverified"):
            development.audit_capture(data)

    def test_suite_source_and_reply_boundaries(self):
        data = fixture("evidence/alpha3/preview-windows.json")
        data["planner_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "suite identity"):
            development.audit_suite(
                development.ROOT, data, "Windows", "preview_requests.json"
            )
        answer = fixture("evidence/alpha3/answer-linux.json")
        answer["execution_enabled_from_answer"] = True
        with self.assertRaisesRegex(ValueError, "isolation"):
            development.audit_integration(answer, "Linux", "answer")

    def test_reject_ocr_mismatch_and_mislabeled_physical_test(self):
        data = fixture("evidence/alpha3/ocr-windows.json")
        data["cases"][0]["median_ms"]["production"] += 1
        with self.assertRaisesRegex(ValueError, "OCR timing"):
            development.audit_reader(data, "Windows")
        key = fixture("evidence/alpha3/stop-key-windows.json")
        key["physical_input_tested"] = True
        with self.assertRaisesRegex(ValueError, "shortcut"):
            development.audit_shortcut(key)

    def test_launcher_rejects_unreleased_drag(self):
        launcher = fixture("evidence/alpha3/launcher-windows.json")
        launcher["panels"]["workbench"]["held_button_released"] = False
        with self.assertRaisesRegex(ValueError, "workbench"):
            development.audit_launcher(launcher, "Windows")

    def test_replanning_cannot_silently_reuse_effects(self):
        data = fixture("evidence/alpha3/replan-qualification-linux.json")
        data["cases"][0]["results"] = [{"verified": True}]
        with self.assertRaisesRegex(ValueError, "output mismatch"):
            development.audit_suite(
                development.ROOT,
                data,
                "Linux",
                "qualification.json",
                revised=True,
                plans_only=True,
            )

    def test_desk_blind_misses_and_changed_parser(self):
        data = fixture("evidence/alpha3/desk-before-linux.json")
        summary = development.audit_suite(
            development.ROOT, data, "Linux", "desk.json", blind=True
        )
        self.assertEqual(summary["exact_plans"], 7)
        self.assertEqual(summary["verified_actions"], 2)
        revised = fixture("evidence/alpha3/desk-after-linux.json")
        revised["parser_sha256"]["heading_phrases.py"] = ""
        with self.assertRaisesRegex(ValueError, "parser identity"):
            development.audit_suite(
                development.ROOT, revised, "Linux", "desk.json", revised=True
            )

    def test_predictive_requires_stop_without_delivery(self):
        data = fixture("sim/motion/evidence-predictive-linux.json")
        stopped = next(
            row for row in data["rows"] if row["scenario"] == "stop-dispatch"
        )
        stopped["decision"] = "bounded-lead"
        with self.assertRaisesRegex(ValueError, "Stop checkpoint"):
            development.audit_motion(data, "Linux", predictive=True)
        stopped["decision"] = "stopped"
        example = next(row for row in data["rows"] if row["pointer_events"])
        stopped["pointer_events"] = copy.deepcopy(example["pointer_events"])
        with self.assertRaisesRegex(ValueError, "pointer event"):
            development.audit_motion(data, "Linux", predictive=True)


if __name__ == "__main__":
    unittest.main()
