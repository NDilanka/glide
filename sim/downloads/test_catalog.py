"""Exercise one-file language against the current offline queue."""

import hashlib
import unittest
from dataclasses import replace

from .catalog import CATALOG, FILES, document_request, resolve, unique


def _file(key, label, filename):
    return replace(CATALOG[0], key=key, label=label, filename=filename)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.brief = _file("brief", "Morning Brief", "morning-brief.txt")
        self.map = _file("map", "Trail Map", "trails-2026.pdf")
        self.guide = _file("guide", "Birds and Blooms", "field notes.txt")
        self.rows = (self.brief, self.map, self.guide)

    def test_catalog_still_uses_stable_names_and_file_bytes(self):
        self.assertEqual(tuple(item.key for item in CATALOG), tuple(FILES))
        for item in CATALOG:
            self.assertEqual(hashlib.sha256(FILES[item.key]).hexdigest(), item.sha256)
            self.assertEqual(len(FILES[item.key]), item.size)

    def test_bare_names_filenames_and_polite_saving_requests(self):
        examples = (
            ("  MORNING   BRIEF  ", self.brief),
            ("TRAILS-2026.PDF", self.map),
            ('"field notes.txt"', self.guide),
            ("Could you please save me a copy of the Morning Brief?", self.brief),
            ("Please, download the Trail Map document for me.", self.map),
            ("I’d like to save the file named “trails-2026.pdf”.", self.map),
            ("Would you mind downloading Birds and Blooms for me, please?", self.guide),
            ("Could I get a copy of the file called Morning Brief?", self.brief),
            ("I would like you to download the Morning Brief report.", self.brief),
            ("I want to save the file titled Trail Map.", self.map),
            ("Save the Birds and Blooms, please!", self.guide),
        )
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertIs(resolve(text, reversed(self.rows)), expected)

    def test_explicit_repairs_must_ground_each_request(self):
        for text, expected in (
            ("Save Morning Brief, actually Trail Map", self.map),
            ("Download Morning Brief — no, I meant trails-2026.pdf.", self.map),
            ("Save Trail Map; on second thought, save the Morning Brief.", self.brief),
            (
                "Please download Trail Map. Sorry, make that Birds and Blooms instead.",
                self.guide,
            ),
            (
                "Morning Brief, no wait, Trail Map. Actually, field notes.txt.",
                self.guide,
            ),
            ("Save Music, actually Weather", CATALOG[0]),
        ):
            with self.subTest(text=text):
                self.assertIs(resolve(text, (*self.rows, *CATALOG)), expected)
        for text in (
            "Save Missing File, actually Morning Brief",
            "Save Morning Brief, actually Missing File",
            "Save Morning Brief, actually never mind",
            "Save Morning Brief, actually Trail Map, actually Morning Brief, actually Trail Map",
        ):
            with self.subTest(text=text):
                self.assertIsNone(resolve(text, self.rows))

    def test_rejects_duplicate_labels_keys_and_cross_type_aliases(self):
        for collision in (
            self.brief,
            _file("other", " Ｍorning   Brief ", "archive.txt"),
            _file("brief", "Recycled identity", "archive.txt"),
        ):
            with self.subTest(collision=collision):
                rows = (*self.rows, collision)
                self.assertIsNone(unique("Morning Brief", rows))
                self.assertIsNone(resolve("Save morning-brief.txt", rows))
                self.assertIsNone(
                    resolve("Save Morning Brief, actually Trail Map", rows)
                )
        self.assertIsNone(
            resolve(
                "trailS-2026.pdf",
                (*self.rows, _file("other", "Other", "trails-2026.pdf")),
            )
        )
        self.assertIsNone(
            resolve(
                "Save trails-2026.pdf",
                (*self.rows, _file("other", "trails-2026.pdf", "other.txt")),
            )
        )
        self.assertIsNone(unique("morning-brief.txt", self.rows))
        self.assertIs(unique(" Morning  Brief ", iter(self.rows)), self.brief)

    def test_literal_title_collision_requires_a_single_interpretation(self):
        report = _file("report", "Morning Brief Report", "morning-report.txt")
        literal = _file("literal", "Morning Brief, Actually Trail Map", "literal.txt")
        open_enrollment = _file("enrollment", "Open Enrollment", "enrollment.txt")
        rows = (*self.rows, report, literal, open_enrollment)
        self.assertIsNone(resolve("Save Morning Brief Report", rows))
        self.assertIs(resolve('Save "Morning Brief Report"', rows), report)
        self.assertIsNone(resolve("Save Morning Brief, actually Trail Map", rows))
        self.assertIs(
            resolve('Save "Morning Brief, Actually Trail Map"', rows), literal
        )
        self.assertIs(resolve("Save Open Enrollment", rows), open_enrollment)
        self.assertIsNone(resolve("Open Enrollment", rows))

    def test_rejects_destinations_compound_tasks_negations_and_absent_names(self):
        alternate = _file("compound", "Morning Brief and Trail Map", "both.txt")
        destination = _file("destination", "Morning Brief to Desk", "other.txt")
        unsafe_action = _file("action", "Open the Morning Brief", "action.txt")
        rows = (*self.rows, alternate, destination, unsafe_action)
        for text in (
            None,
            "",
            " " * 257,
            "Save Morning Brief\n",
            "Save Invisible Notes",
            "Save Weather",
            "Save Morning",
            "Save trails-2026",
            "Don't save Morning Brief.",
            "Save Morning Brief, not Trail Map.",
            "No, save Morning Brief.",
            "Save Morning Brief, actually cancel that.",
            "She said, 'save Morning Brief'.",
            "Open the Morning Brief",
            "Could you rename Morning Brief?",
            "Save Morning Brief and email it.",
            "Save Morning Brief. Then download Trail Map.",
            "Save Morning Brief, actually open Trail Map.",
            "Save Morning Brief and Trail Map",
            "Save Morning Brief or Trail Map",
            "Save Morning Brief & Trail Map",
            "Save Morning Brief, Trail Map",
            "Save Morning Brief to Desk",
            "Save Morning Brief into downloads",
            "Save Morning Brief in downloads",
            "Download Trail Map as trail-copy.pdf",
            "Save ../morning-brief.txt",
            r"Save .\morning-brief.txt",
            "Save C:morning-brief.txt",
            "Save https://example.test/trails-2026.pdf",
        ):
            with self.subTest(text=text):
                self.assertIsNone(resolve(text, rows))


class DocumentRequestTests(unittest.TestCase):
    def test_clear_document_followups(self):
        for text in (
            "Turn it into a document",
            "Could you make a Word document from that file?",
            "Convert that to DOCX.",
            "  PLEASE, turn this sample into a new Microsoft Word document! ",
            "Would you mind converting what I just saved to a DOCX file?",
            "Create a Word doc out of the file you just saved, please.",
            "I’d like a document using the last saved sample.",
            "Can you make it a Word document for me, please?",
            "Could you make a document for me from the file we just saved?",
            "I would like you to save the just-saved file as .docx.",
        ):
            with self.subTest(text=text):
                self.assertIs(document_request(text), True)
                self.assertIsNone(resolve(text, CATALOG))

    def test_ambiguous_requests_and_additional_operations_are_refused(self):
        for text in (
            None,
            "",
            " " * 257,
            "Turn it into a document\n",
            "Convert it to DOCX\u202e",
            "Could you make a Word document?",
            "A Word document from that file",
            "Turning it into a document",
            "Make a document from the file I saved.",
            "Convert the selected file to DOCX.",
            "Convert either it or the previous file to DOCX.",
            "Turn it into a Word document or a PDF.",
            "Maybe convert it to DOCX.",
            "Do not turn it into a document.",
            "Would you mind not converting it to DOCX?",
            "Turn it into a document, actually never mind.",
            "Turn it into a document instead of the original.",
            "“Turn it into a document.”",
            'She asked, "Could you make a document from it?"',
            'The note says to "convert that to DOCX".',
            "Turn Weather into a document.",
            "Make a DOCX from weather.txt.",
            r"Convert C:\reports\weather.txt to DOCX.",
            "Make a document from ../weather.txt.",
            "Save it as report.docx.",
            "Convert it to DOCX in Downloads.",
            "Convert it to DOCX and email it to me.",
            "Make a document from it, then delete the sample.",
            "Make a document from it and from the previous file.",
            "Turn it into a DOCX with a different heading.",
            "Make it an Excel document.",
            "Convert it to .docm.",
            "Open that in Word.",
            "Save the Weather file.",
        ):
            with self.subTest(text=text):
                self.assertIs(document_request(text), False)

    def test_document_intent_cannot_be_mistaken_for_a_save_alias(self):
        text = "Convert it to DOCX"
        literal = _file("literal", text, "literal.txt")
        self.assertIsNone(resolve(text, (literal,)))
        self.assertIsNone(
            resolve(f"Save Weather, actually {text}", (*CATALOG, literal))
        )
        self.assertIs(resolve(f'Save "{text}"', (literal,)), literal)


if __name__ == "__main__":
    unittest.main()
