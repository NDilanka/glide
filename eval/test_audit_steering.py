import json
import tempfile
import unittest
from pathlib import Path

from eval import audit_steering as audit


def receipt(name):
    return audit.read_json(
        (audit.EVIDENCE / f"{name}.json").read_text(encoding="utf-8")
    )


class SteeringEvidenceTests(unittest.TestCase):
    def test_recorded_receipts_include_physical_misses(self):
        result = audit.audit()
        self.assertTrue(result["ok"], result["invalid"])
        self.assertEqual(
            result["scope"], "receipt integrity only, including physical failures"
        )
        checked = result["validated"]
        self.assertEqual(len(checked), 14)
        self.assertEqual(checked["checked-physical-windows.json"]["intent"], 2)
        self.assertEqual(checked["guided-windows.json"]["wrong_final"], 2)
        for platform in ("linux", "windows"):
            with self.subTest(platform=platform):
                self.assertEqual(checked[f"paced-{platform}.json"]["passed_trials"], 16)
                self.assertEqual(checked[f"panel-{platform}.json"]["checks"], 15)
                self.assertEqual(checked[f"motion-{platform}.json"]["passed"], 12)
        self.assertEqual(
            checked["comparison-linux.json"]["summary"]["all"]["clips"], 40
        )
        self.assertEqual(checked["openai-loopback.json"]["checks"], 5)

    def test_comparison_recomputes_summaries_and_requires_unique_trials(self):
        data = receipt("comparison-linux")
        data["summary"]["repair"]["vosk"]["exact_words"] -= 1
        with self.assertRaisesRegex(ValueError, "summary differs"):
            audit.comparison(data)
        data = receipt("comparison-linux")
        data["trials"][1] = data["trials"][0]
        with self.assertRaisesRegex(ValueError, "duplicate comparison trial"):
            audit.comparison(data)

    def test_comparison_rejects_impossible_consistent_summary(self):
        data = receipt("comparison-linux")
        row = data["trials"][0]["vosk"]
        self.assertTrue(row["automatic_intent_correct"])
        row["wrong_target_emitted"] = True
        for group in ("repair", "all"):
            data["summary"][group]["vosk"]["wrong_target_emitted"] += 1
        with self.assertRaisesRegex(ValueError, "impossible positive outcome"):
            audit.comparison(data)

        # A real wrong target is still valid evidence when reported as incorrect.
        row["automatic_intent_correct"] = False
        for group in ("repair", "all"):
            data["summary"][group]["vosk"]["automatic_intent_correct"] -= 1
        actual = audit.comparison(data)["summary"]
        self.assertEqual(actual["all"]["vosk"]["wrong_target_emitted"], 1)

    def test_comparison_does_not_treat_booleans_as_counts_or_counts_as_flags(self):
        data = receipt("comparison-linux")
        data["summary"]["simple"]["direct_whisper"]["suggestion_offered"] = True
        with self.assertRaisesRegex(ValueError, "invalid comparison summary count"):
            audit.comparison(data)
        data = receipt("comparison-linux")
        data["trials"][0]["vosk"]["transcribed"] = 1
        with self.assertRaisesRegex(ValueError, "nonboolean comparison flag"):
            audit.comparison(data)

    def test_paced_checks_success_counts_and_measured_clock_bounds(self):
        mutations = (
            ("repair", "passed", 3, "missing successful trials"),
            ("ambiguous", "wrong_preview_turns", 1, "preview conflicts"),
            ("final", "samples", 5, "sample count conflicts"),
            ("preview", "wall_p50_ms", 500, "wall latency precedes"),
            ("preview", "audio_max_ms", 1401, "audio clock or frame size"),
        )
        for platform in ("linux", "windows"):
            for category, key, value, error in mutations:
                with self.subTest(platform=platform, category=category, key=key):
                    data = receipt(f"paced-{platform}")
                    section = (
                        "cases"
                        if category in audit.PACED_CASES
                        else "latency_from_replay_start"
                    )
                    data[section][category][key] = value
                    with self.assertRaisesRegex(ValueError, error):
                        audit.paced(data)

    def test_panel_accepts_extra_boolean_flags_and_rejects_failed_checks(self):
        data = receipt("panel-linux")
        before = audit.panel(data)
        data["extra_enabled"] = True
        data["extra_disabled"] = False
        after = audit.panel(data)
        self.assertEqual(after["additional_flags"], before["additional_flags"] + 2)
        self.assertEqual(
            after["additional_true_flags"], before["additional_true_flags"] + 1
        )
        data["extra_disabled"] = 0
        with self.assertRaisesRegex(ValueError, "nonboolean additional panel field"):
            audit.panel(data)
        del data["extra_disabled"]
        data["tracks_ended"] = False
        with self.assertRaisesRegex(ValueError, "panel check failed"):
            audit.panel(data)

    def test_both_panels_require_both_follow_checks(self):
        for platform in ("linux", "windows"):
            for flag in ("follow_moved_label", "follow_missing_label_cleared"):
                with self.subTest(platform=platform, flag=flag):
                    data = receipt(f"panel-{platform}")
                    data[flag] = False
                    with self.assertRaisesRegex(
                        ValueError, f"panel check failed for {flag}"
                    ):
                        audit.panel(data)
                    del data[flag]
                    with self.assertRaisesRegex(ValueError, "missing panel fields"):
                        audit.panel(data)

    def test_motion_requires_matching_fixture_counts_and_safe_outcomes(self):
        mutations = (
            ("synthetic", False, "lacks synthetic"),
            ("single_cpu_affinity", 1, "single-CPU provenance"),
            ("seed", 1, "unexpected motion fixture"),
            ("arrival_radius_source_px", 9, "unexpected motion fixture"),
            ("passed", True, "invalid motion count"),
            ("passed", 11, "did not complete every trial"),
            (
                "failures",
                [{"trial": 12, "error": "RuntimeError"}],
                "did not complete every trial",
            ),
            ("late_replies_without_motion", 11, "coverage differs"),
            ("in_motion_takeovers", 11, "coverage differs"),
            ("scene_clicks", 1, "reported scene clicks"),
        )
        for platform in ("linux", "windows"):
            for field, value, error in mutations:
                with self.subTest(platform=platform, field=field, value=value):
                    data = receipt(f"motion-{platform}")
                    data[field] = value
                    with self.assertRaisesRegex(ValueError, error):
                        audit.motion(data)

    def test_motion_rejects_impossible_and_nonfinite_timings(self):
        for platform in ("linux", "windows"):
            with self.subTest(platform=platform):
                data = receipt(f"motion-{platform}")
                takeover = data["key_dispatch_to_observed_pause_ms"]
                for bad_p95 in (takeover["p50"] - 1, float("inf")):
                    old_p95, takeover["p95"] = takeover["p95"], bad_p95
                    with self.assertRaisesRegex(ValueError, "invalid motion latency"):
                        audit.motion(data)
                    takeover["p95"] = old_p95
                data["scene_change_to_arrival_ms"] = {"p50": 1, "p95": 2}
                with self.assertRaisesRegex(
                    ValueError, "arrival precedes the first movement"
                ):
                    audit.motion(data)

    def test_no_synthetic_or_extra_data_in_physical_evidence(self):
        with self.assertRaises(ValueError):
            audit.physical(
                receipt("checked-synthetic-windows-base-final"), checked=True
            )
        for field in ("transcript", "recording", "device"):
            data = receipt("guided-windows")
            data["trials"][0][field] = "unexpected"
            with self.assertRaises(ValueError):
                audit.physical(data, checked=False)

    def test_confirmed_counts_are_recomputed(self):
        data = receipt("confirmed-windows")
        data["summary"]["all"]["accepted"] += 1
        with self.assertRaises(ValueError):
            audit.confirmed(data)

    def test_hosted_transport_cannot_validate_as_loopback(self):
        data = receipt("openai-loopback")
        data["transport"] = "hosted WebSocket"
        with self.assertRaisesRegex(ValueError, "unexpected loopback transport"):
            audit.loopback(data)

    def test_rejects_duplicate_json_fields_and_nonfinite_numbers(self):
        for text, error in (
            ('{"nested":{"x":1,"x":2}}', "duplicate JSON field"),
            ('{"x":NaN}', "nonfinite JSON number"),
            ('{"x":Infinity}', "nonfinite JSON number"),
            ('{"x":1e999}', "nonfinite JSON number"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, error):
                audit.read_json(text)

    def test_missing_and_invalid_receipts_are_independent(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "paced-linux.json").write_text("[]", encoding="utf-8")
            valid = json.dumps(receipt("panel-linux"))
            (directory / "panel-linux.json").write_text(valid, encoding="utf-8")
            windows = receipt("panel-windows")
            windows["follow_missing_label_cleared"] = False
            (directory / "panel-windows.json").write_text(
                json.dumps(windows), encoding="utf-8"
            )
            result = audit.audit(directory)
        self.assertFalse(result["ok"])
        self.assertEqual(list(result["validated"]), ["panel-linux.json"])
        self.assertEqual(
            result["invalid"],
            {
                "paced-linux.json": "unexpected paced fields",
                "panel-windows.json": "panel check failed for follow_missing_label_cleared",
            },
        )
        self.assertEqual(
            result["missing"],
            [
                "paced-windows.json",
                "comparison-linux.json",
                "comparison-windows.json",
                "motion-linux.json",
                "motion-windows.json",
                "openai-loopback.json",
                "openai-loopback-windows.json",
                "confirmed-linux.json",
                "confirmed-windows.json",
                "guided-windows.json",
                "checked-physical-windows.json",
            ],
        )


if __name__ == "__main__":
    unittest.main()
