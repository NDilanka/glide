"""Grammar routing and literal ambiguity at the typed button-review boundary."""

import unittest
from unittest.mock import Mock

from .voice_review import SpokenReview
from .voice_target import VoiceTargets


class TypedRepairTests(unittest.TestCase):
    def setUp(self):
        self.review = Mock(spec=SpokenReview)
        self.review.targets = VoiceTargets(
            {
                "buttons": [
                    {"label": label, "ambiguous": blocked, "bounds": [2, 3, 40, 20]}
                    for label, blocked in (
                        ("Reports", False),
                        ("North Gate", False),
                        ("North Gate Tab", True),
                    )
                ]
            }
        )

    def route(self, phrase):
        return SpokenReview.typed_locator(self.review, 19, phrase)

    def test_terminal_point_uses_fresh_snapshot_and_existing_review(self):
        self.assertTrue(self.route("Point out Reports. Actually, show the North Gate."))
        self.review._begin.assert_called_once_with(19)
        self.assertEqual(self.review.name, "North Gate")
        self.review._propose.assert_called_once_with()

    def test_blocked_literal_competes_with_eligible_shorter_name(self):
        for request in (
            "Find the North Gate tab",
            "Show the North Gate tab, actually Reports",
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.route(request)
        self.review._propose.assert_not_called()

    def test_overlay_operations_negation_and_reporting_cannot_be_planned(self):
        for request in (
            "Draw a circle around Reports",
            "Add a note that says Reports",
            "Clear",
            "They told me to locate Reports",
            "Never point at Reports",
            "“Find Reports”",
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.route(request)
        self.review._propose.assert_not_called()

    def test_existing_action_forms_reach_original_planner_without_starting_voice(self):
        for request in (
            "Please put Late show in Caption",
            "Open Reports",
            "Choose Blue from Color",
        ):
            with self.subTest(request=request):
                self.assertFalse(self.route(request))
        self.review._begin.assert_not_called()
        self.review._propose.assert_not_called()
