import json
import unittest
from pathlib import Path

from language.heading_phrases import extract_heading


class HeadingPhraseTests(unittest.TestCase):
    def test_frozen_requests_and_isolated_clauses(self):
        records = json.loads(
            (Path(__file__).resolve().parents[1] / "eval/desk.json").read_text()
        )
        for row in records:
            heading = next(
                (action for action in row["expected"] if action["verb"] == "heading"),
                None,
            )
            request = row["instruction"]
            if row["id"] == "desk07":
                self.assertIsNone(extract_heading(request))
                request = request.split("After that, ")[1]
            elif row["id"] == "desk09":
                self.assertIsNone(extract_heading(request))
                request = request.split(" Then ")[0]
            with self.subTest(row=row["id"]):
                self.assertEqual(
                    extract_heading(request),
                    (heading["title"], heading["text"]) if heading else None,
                )

    def test_exact_printable_literals(self):
        cases = [
            (
                "Please make a fresh memo with the heading “A: B?!” containing “ Wait.  Then go! ”",
                ("A: B?!", " Wait.  Then go! "),
            ),
            (
                "Start a document named 'Today's work' and put exactly 'Don’t change it.' in its body.",
                ("Today's work", "Don’t change it."),
            ),
            (
                "I need a Word doc for our team. Name it “Times” and place “At 4:30.” in the body.",
                ("Times", "At 4:30."),
            ),
        ]
        for request, expected in cases:
            self.assertEqual(extract_heading(request), expected)

    def test_reject_extra_effects_and_ambiguous_fields(self):
        requests = [
            'Edit a Word document titled "A" containing "B".',
            'Create a Word doc titled "A" containing "B" and email it.',
            'Create a Word doc titled "A" containing "B" in "C".',
            'Create a Word doc titled "A" containing B.',
            'I need a Word doc for the team and print. Call it "T" and put exactly "B" in the body.',
            'I need a Word doc. Rename the old file "A" and put "B" in the body.',
            'Make a Word doc titled "A" with one body line, " ".',
            'Create a Word doc titled “A" containing “B”.',
            'Create a Word doc titled "A" containing "B\nC".',
            'Create a Word doc titled "A" containing "' + "b" * 481 + '".',
        ]
        for request in requests:
            with self.subTest(request=request):
                self.assertIsNone(extract_heading(request))
