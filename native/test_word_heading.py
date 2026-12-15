"""Regression checks for the independent OOXML witness and preview boundary."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from word_heading import W, read_back, seed, validate_text, work


class HeadingChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source.docx"
        self.title = "Review <Q2> & follow-up"
        self.body = "Next meeting: Friday."
        seed(self.source, self.title, self.body)

    def save_sample(self, index=0, text=None, *, custom=False, line_break=False):
        with ZipFile(self.source) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        doc = ET.fromstring(parts["word/document.xml"])
        p = doc.findall(f"{W}body/{W}p")[index]
        properties = ET.Element(W + "pPr")
        p.insert(0, properties)
        ET.SubElement(properties, W + "pStyle", {W + "val": "Titre1"})
        styles = ET.Element(W + "styles")
        style = ET.SubElement(styles, W + "style", {
            W + "styleId": "Titre1", W + "type": "paragraph", W + "customStyle": str(int(custom)),
        })
        ET.SubElement(ET.SubElement(style, W + "pPr"), W + "outlineLvl", {W + "val": "0"})
        if text is not None:
            p.find(f"{W}r/{W}t").text = text
        if line_break:
            ET.SubElement(p.find(W + "r"), W + "br")
        parts["word/document.xml"] = ET.tostring(doc)
        parts["word/styles.xml"] = ET.tostring(styles)
        path = self.root / "sample.docx"
        with ZipFile(path, "w", ZIP_DEFLATED) as out:
            for name, data in parts.items():
                out.writestr(name, data)
        return path

    def test_preview_has_no_process_or_output(self):
        output = self.root / "absent"
        with patch("word_heading.subprocess.Popen", side_effect=AssertionError("preview launched a process")):
            self.assertEqual(work("preview", self.title, self.body, output)["mode"], "preview")
        self.assertFalse(output.exists())

    def test_seed_is_plain_and_refuses_an_overwrite(self):
        read_back(self.source, self.title, self.body, formatted=False)
        with self.assertRaises(ValueError):
            read_back(self.source, self.title, self.body, formatted=True)
        with self.assertRaises(FileExistsError):
            seed(self.source, self.title, self.body)

    def test_independent_style_and_contents(self):
        read_back(self.save_sample(), self.title, self.body, formatted=True)
        for change in ({"index": 1}, {"text": "Changed"}, {"custom": True}, {"line_break": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_back(self.save_sample(**change), self.title, self.body, formatted=True)

    def test_refuse_invalid_text(self):
        for title, body in [("", "test"), ("t" * 161, "b"), ("t", "two\nlines"), ("t", "b" * 481)]:
            with self.assertRaises(ValueError):
                validate_text(title, body)


if __name__ == "__main__":
    unittest.main()
