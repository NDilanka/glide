import unittest
from threading import Event
from unittest.mock import Mock

from panel import describe_action
from planner import Refuse, plan, validate
from runtime_host import execute_plan


class HeadingTests(unittest.TestCase):
    def test_exact_title_and_body(self):
        model = Mock()
        result = plan(
            'Create a document titled "Review" containing "A & B." Then create a bar chart of P 5 and Q 7.',
            model,
        )
        self.assertEqual(
            result,
            [
                {"verb": "heading", "title": "Review", "text": "A & B."},
                {"verb": "chart", "items": [["P", 5], ["Q", 7]]},
            ],
        )
        self.assertIn("Review", describe_action(result[0])[1])
        model.infer.assert_not_called()

    def test_malformed(self):
        model = Mock()
        for bad in [
            'Create a document titled "A"',
            'Create a memo titled "A" containing "B" tonight',
            'Create a document titled "T" containing "B" then delete it',
            'Create a document titled "T" containing "B" in "path"',
        ]:
            with self.subTest(bad=bad), self.assertRaises(Refuse):
                plan(bad, model)
        for field in (
            {"title": " "},
            {"text": "B\n"},
            {"title": "T" * 161},
            {"path": "X"},
        ):
            with self.assertRaises(Refuse):
                validate({"verb": "heading", "title": "A", "text": "B", **field})

    def test_cancel_before_office(self):
        stop = Event()
        stop.set()
        self.assertEqual(
            execute_plan(
                [{"verb": "heading", "title": "A", "text": "B"}],
                stop=stop,
                warm_ocr=None,
                edge=False,
                output_dir=None,
            ),
            [],
        )
