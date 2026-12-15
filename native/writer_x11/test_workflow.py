import tempfile
import unittest
from pathlib import Path

from workflow import Refused, SEED, check_text, file_stamp, make_document, readback


class WriterTests(unittest.TestCase):
    def test_supported_text(self):
        for text in ("Agenda 12", "Review complete.", "A"):
            check_text(text)

    def test_reject_multiline_or_unmapped_keys(self):
        for text in ("", "two\nlines", "two  spaces", "!Write", "a" * 101):
            with self.subTest(text=text), self.assertRaises(Refused):
                check_text(text)

    def test_fresh_document_exclusivity_and_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "Review.odt"
            make_document(original)
            first = file_stamp(original)
            self.assertEqual(readback(original), SEED)
            with self.assertRaises(FileExistsError):
                make_document(original)
            new = original.with_suffix(".new")
            make_document(new)
            new.replace(original)
            self.assertNotEqual(file_stamp(original), first)
