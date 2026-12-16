"""A location is a temporary reference, never a save approval."""

import json
import unittest
from dataclasses import replace
from pathlib import Path

from .catalog import CATALOG
from .check_guidance import check
from .guidance import interpret


class GuidanceTests(unittest.TestCase):
    def test_generated_boards_match_receipts(self):
        evidence=Path(__file__).resolve().parents[2] / "evidence" / "review"
        for transfer, name, counts in (
            (False, "reference-final", (12, 8, 20)),
            (True, "reference-transfer-final", (11,4,15)),
        ):
            report=check(transfer=transfer)
            self.assertEqual(tuple(report["correct"].values()), counts)
            self.assertFalse(report["errors"])
            self.assertEqual(report,json.loads((evidence/(name+".json")).read_bytes()))

    def test_typed_save_and_reference_do_not_confuse_a_literal_it(self):
        weather=CATALOG[0]
        literal=replace(weather,key="it",label="It",filename="It.md")
        for utterance in ("Save it", "Please save it!", "Go ahead and save it."):
            for reference in (None, weather, literal):
                self.assertEqual(interpret(utterance, (*CATALOG,literal),reference),("none",None))
        self.assertEqual(interpret("Save It.md",(*CATALOG,literal)),("review",literal))
        self.assertEqual(interpret("Save it",CATALOG,weather),("review",weather))
        self.assertEqual(interpret("Download weather.txt",CATALOG),("review",weather))

    def test_reference_must_still_be_exact_and_unique(self):
        weather=CATALOG[0]
        for other in (
            replace(weather, label="Other"),
            replace(weather, key="substitute"),
            replace(weather, filename="weather.md"),
            replace(weather, sha256="a"*64),
            replace(weather, size=weather.size+1),
        ):
            rows=(other,*CATALOG[1:])
            self.assertEqual(interpret("Download that one",rows,weather),("none",None))
        self.assertEqual(interpret("Save it",(*CATALOG,weather),weather),("none",None))

    def test_quoted_veto_word_only_locates_and_never_authorizes(self):
        title=replace(CATALOG[0], label="Do Not Send", filename="Do-Not-Send.txt")
        self.assertEqual(interpret('Where is "Do Not Send"?',[title]),("highlight",title))
        for text in (
            'Save "Do Not Send"',
            'Where is "Do Not Send"? Send it.',
            'Don’t show me "Do Not Send".',
            'Show "Do Not Send" and "Do Not Send".',
            'The instruction says “Where is Do Not Send?”',
        ):
            self.assertEqual(interpret(text,[title],title),("none",None))

    def test_description_qualifiers_and_instruction_boundaries(self):
        self.assertEqual(interpret("Where in this list is Weather?",CATALOG),("highlight",CATALOG[0]))
        for text in (
            None,
            "Where is Weather, the .md file?",
            "Where is Weather, the PDF version?",
            "Where is Weather? Delete it.",
            "Show Weather and then save it.",
            "Save this one then send it",
            "Forget that. Save the highlighted file",
            "Do not save it.",
            "Where is Weather?\nSave it",
            "Save it in Reports",
            "Go ahead and cancel that download",
            "Show me the file named Calendar" + " " * 256,
        ):
            with self.subTest(text=text):
                self.assertEqual(interpret(text,CATALOG,CATALOG[0]),("none",None))
