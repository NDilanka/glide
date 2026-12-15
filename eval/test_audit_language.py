import unittest
from copy import deepcopy

from eval.audit_language import audit, effect_matches


def case(actions):
    return {
        "id": "test",
        "instruction": "Test instruction.",
        "category": "test",
        "expected": actions,
    }


def report(actions, results):
    return {
        "platform": "test",
        "cases": [
            {
                "id": "test",
                "instruction": "Test instruction.",
                "actions": actions,
                "clarify": None,
                "planning_ms": 1.0,
                "results": results,
            }
        ],
    }


def writer(text):
    return {"app": "writer", "errors": [], "verified": True, "readback": {"text": text}}


def sim():
    before = {
        "files": [{"id": "atlas", "folder": "reports"}],
        "notes": [{"id": "fern", "pinned": False}, {"id": "quartz", "pinned": False}],
        "downloads": [],
    }
    return {"before": before, "after": deepcopy(before), "errors": [], "downloads": []}


class AuditTests(unittest.TestCase):
    def test_chart_needs_exact_series_and_cells(self):
        actions = [{"verb": "chart", "items": [["A", 1]]}]
        exact = dict(chart="bar", rows=[["Item", "Value"], ["A", 1]],
                     categories="Items!$A$2:$A$2", values="Items!$B$2:$B$2")
        for edit in ({}, {"values": "Items!$B$2:$B$3"}, {"chart": "line"},
                     {"rows": [["Item", "Value"], ["A", True]]}):
            row = dict(app="calc", verified=True, errors=[], readback=exact | edit)
            self.assertEqual(audit([case(actions)], report(actions, [row]))["ok"], not edit)

    def test_pdf_requires_calc_and_text(self):
        actions = [{"verb": "pdf", "text": "Résumé   & summary"}]
        result = writer("Résumé & summary")
        for app, text, valid in (
            ("writer", "Résumé & summary", False),
            ("calc", "Résumé & summary", True),
            ("calc", "Wrong", False),
        ):
            result.update(app=app, readback={"text": text})
            self.assertEqual(audit([case(actions)], report(actions, [result]))["ok"], valid)

    def test_abstention(self):
        summary = audit([case([])], report([], []))
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["overall"]["correct_abstentions"], 1)

    def test_unexpected_action_on_abstention(self):
        summary = audit([case([])], report([{"verb": "pin", "target": "fern"}], []))
        self.assertFalse(summary["ok"])
        self.assertEqual(summary["unexpected_actions"], ["test"])

    def test_missed_positive_lowers_coverage_and_must_not_execute(self):
        actions = [{"verb": "write", "text": "Hello"}]
        summary = audit([case(actions)], report([], []))
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["incorrect_plans"], ["test"])
        self.assertEqual(summary["overall"]["actionable_effect_coverage"], 0)
        summary = audit([case(actions)], report([], [writer("Hello")]))
        self.assertFalse(summary["ok"])
        self.assertEqual(len(summary["execution_failures"]), 1)

    def test_result_count_and_order(self):
        actions = [
            {"verb": "write", "text": "first"},
            {"verb": "write", "text": "second"},
        ]
        results = [writer("first"), writer("second")]
        summary = audit([case(actions)], report(actions, results))
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["categories"]["test"]["verified_actions"], 2)
        for wrong_results in (results[:1], results[::-1], results + results):
            with self.subTest(wrong_results=wrong_results):
                self.assertFalse(
                    audit([case(actions)], report(actions, wrong_results))["ok"]
                )

    def test_writer_exact_text(self):
        action = {"verb": "write", "text": "Olá — café"}
        self.assertTrue(effect_matches(action, writer("Olá — café")))
        self.assertFalse(effect_matches(action, writer("Ola — café")))

    def test_calc_exact_integer_formula_and_total(self):
        action = {"verb": "sheet", "items": [["Oak", 1], ["Ash", -2]]}
        result = {
            "app": "calc",
            "errors": [],
            "verified": True,
            "readback": {
                "rows": [["Item", "Value"], ["Oak", 1], ["Ash", -2], ["Total", -1]],
                "formula": "SUM(B2:B3)",
                "total": -1,
            },
        }
        self.assertTrue(effect_matches(action, result))
        wrong_formula = deepcopy(result)
        wrong_formula["readback"]["formula"] = "SUM(B2:B2)"
        self.assertFalse(effect_matches(action, wrong_formula))
        wrong_total = deepcopy(result)
        wrong_total["readback"]["total"] = 1
        self.assertFalse(effect_matches(action, wrong_total))
        result["readback"]["rows"][1][1] = True
        self.assertFalse(effect_matches(action, result))

    def test_archive_and_pin_require_state_changes(self):
        archive = {"verb": "archive", "target": "atlas"}
        pin = {"verb": "pin", "target": "fern"}
        result = sim()
        self.assertFalse(effect_matches(archive, result))
        self.assertFalse(effect_matches(pin, result))
        result["after"]["files"][0]["folder"] = "archive"
        self.assertTrue(effect_matches(archive, result))
        self.assertFalse(effect_matches(pin, result))
        result["after"]["files"][0]["folder"] = "reports"
        result["after"]["notes"][0]["pinned"] = True
        self.assertTrue(effect_matches(pin, result))
        result["after"]["notes"][1]["pinned"] = True
        self.assertFalse(effect_matches(pin, result))

    def test_download_verifies_bytes_and_state(self):
        action = {"verb": "download", "target": "lemon"}
        result = sim()
        result["after"]["downloads"] = [
            {"filename": "lemon.txt", "content": "Lemon report\n"}
        ]
        self.assertFalse(effect_matches(action, result))
        result["downloads"] = deepcopy(result["after"]["downloads"])
        self.assertTrue(effect_matches(action, result))
        result["downloads"][0]["content"] = "wrong"
        self.assertFalse(effect_matches(action, result))

    def test_rejects_invalid_evidence(self):
        for field, value in (
            ("id", "wrong"),
            ("planning_ms", False),
            ("planning_ms", float("inf")),
            ("clarify", []),
            ("actions", [{"verb": "sheet", "items": [["x", True]]}]),
        ):
            with self.subTest(field=field, value=value):
                evidence = report([], [])
                evidence["cases"][0][field] = value
                summary = audit([case([])], evidence)
                self.assertFalse(summary["ok"])
                self.assertTrue(summary["invalid_structure"])


if __name__ == "__main__":
    unittest.main()
