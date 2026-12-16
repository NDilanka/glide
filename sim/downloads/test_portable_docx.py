"""Validate the portable document, including how clients locate its styles."""

import unittest
from io import BytesIO
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from native.word_heading import W, read_back

from . import portable_docx
from .catalog import CATALOG
from .document import preview
from .supervisor import MAX_BYTES


class PortableDocxTests(unittest.TestCase):
    def test_each_catalog_file_round_trips_reproducibly(self):
        for row in CATALOG:
            with self.subTest(label=row.label):
                title, body = preview(row)
                payload = portable_docx.render(title, body, Event())
                self.assertLess(len(payload), MAX_BYTES)
                self.assertEqual(payload, portable_docx.render(title, body, Event()))
                read_back(BytesIO(payload), title, body, formatted=True)

    def test_package_relationships_point_to_document_and_its_styles(self):
        rels = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        types = "{http://schemas.openxmlformats.org/package/2006/content-types}"
        with ZipFile(
            BytesIO(portable_docx.render("Title", "Body", Event()))
        ) as archive:
            self.assertEqual(
                set(archive.namelist()),
                {
                    "[Content_Types].xml",
                    "_rels/.rels",
                    "word/document.xml",
                    "word/_rels/document.xml.rels",
                    "word/styles.xml",
                },
            )
            for name, kind, target in (
                ("_rels/.rels", "officeDocument", "word/document.xml"),
                ("word/_rels/document.xml.rels", "styles", "styles.xml"),
            ):
                links = ET.fromstring(archive.read(name)).findall(rels + "Relationship")
                self.assertEqual(len(links), 1)
                self.assertEqual(
                    links[0].get("Type"),
                    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
                    + kind,
                )
                self.assertEqual(links[0].get("Target"), target)
                self.assertIsNone(links[0].get("TargetMode"))

            overrides = ET.fromstring(archive.read("[Content_Types].xml")).findall(
                types + "Override"
            )
            self.assertEqual(
                {node.get("PartName") for node in overrides},
                {"/word/document.xml", "/word/styles.xml"},
            )
            styles = ET.fromstring(archive.read("word/styles.xml"))
            heading = styles.find(f"{W}style[@{W}styleId='Heading1']")
            self.assertEqual(heading.find(W + "name").get(W + "val"), "heading 1")
            for entry in archive.infolist():
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.create_system, 0)

    def test_markup_remains_text_with_unicode_and_edge_spaces(self):
        title, body = "  Earth & sky 🌤  ", '  <w:br/> “Rain” & "shine"  '
        payload = portable_docx.render(title, body, Event())
        read_back(BytesIO(payload), title, body, formatted=True)

    def test_invalid_text_or_missing_cancellation_handle(self):
        for title, body, stop in [
            ("", "body", Event()),
            ("title", " ", Event()),
            ("a" * 161, "b", Event()),
            ("a", "b" * 481, Event()),
            ("a", "two\nparagraphs", Event()),
            (None, "b", Event()),
            ("a", "b", None),
        ]:
            with self.subTest(title=title), self.assertRaises(ValueError):
                portable_docx.render(title, body, stop)

    def test_cancel_before_construction_or_during_readback(self):
        stop = Event()
        stop.set()
        with (
            patch.object(portable_docx, "read_back") as reader,
            self.assertRaises(ValueError),
        ):
            portable_docx.render("Title", "Body", stop)
        reader.assert_not_called()
        stop.clear()
        with (
            patch.object(
                portable_docx, "read_back", side_effect=lambda *a, **kw: stop.set()
            ),
            self.assertRaises(ValueError),
        ):
            portable_docx.render("Title", "Body", stop)


if __name__ == "__main__":
    unittest.main()
