"""Regression tests for literal chart proposals and the plan boundary."""

import unittest
from unittest.mock import Mock

from language import planner


class ChartPlannerTests(unittest.TestCase):
    def test_chart_uses_exact_items_without_model_inference(self):
        model = Mock()
        for request, items in (
            ("Create a bar chart of Pens 7 and Ink 2", [["Pens", 7], ["Ink", 2]]),
            (
                "Could you make a horizontal bar graph with “Paper and Ink” = -2, pluses 0?",
                [["Paper and Ink", -2], ["pluses", 0]],
            ),
        ):
            with self.subTest(request=request):
                self.assertEqual(
                    planner.plan(request, model, explicit_action=True),
                    [{"verb": "chart", "items": items}],
                )
        model.infer.assert_not_called()

    def test_chart_compounds_keep_approval_order(self):
        model = Mock(**{"infer.return_value": "pin"})
        result = planner.plan(
            "Pin Fern, then create a bar chart of Pens 7 and Ink 2.", model
        )
        self.assertEqual(
            result,
            [
                {"verb": "pin", "target": "fern"},
                {"verb": "chart", "items": [["Pens", 7], ["Ink", 2]]},
            ],
        )

    def test_chart_rejects_ambiguous_data_and_unsupported_formats(self):
        model = Mock()
        for request in (
            "Create a pie chart of Pens 7 and Ink 2.",
            "Create a bar chart of Pens 7 Ink 2.",
            "Create a bar chart from the current worksheet.",
            "Create a bar chart of Pens 7.5 and Ink 2.",
            "Create a bar chart of Pens 7 and Pens 2.",
            'Create a bar chart of "=2+2" 1.',
            "Create a bar chart of Pens 7 and Ink 2, then publish it.",
        ):
            with self.subTest(request=request):
                self.assertEqual(planner.decide(request, model)["actions"], [])
        model.infer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
