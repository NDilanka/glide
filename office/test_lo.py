import shutil
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

if __package__:
    from . import lo
else:
    import lo


class OfficeValidationTests(unittest.TestCase):
    def test_preview_does_not_launch_or_create_output(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(lo, "_convert") as convert,
        ):
            output = Path(directory) / "new"
            result = lo.run_office(
                {"verb": "write", "text": "Preview"}, output_dir=output
            )
            self.assertEqual(result, {"app": "writer", "errors": [], "verified": False})
            self.assertFalse(output.exists())
            convert.assert_not_called()

    def test_invalid_inputs_do_not_launch(self):
        for action in (
            {"verb": "write", "text": "hello", "path": "file.docx"},
            {"verb": "write", "text": "\x00"},
            {"verb": "pdf", "text": "test", "source": "existing.pdf"},
            {"verb": "pdf", "text": " "},
            {"verb": []},
            {"verb": "sheet", "items": [["item", True]]},
            {"verb": "sheet", "items": [["item", 10**15]]},
            {"verb": "sheet", "items": [["item", {"formula": "SUM(A1:A2)"}]]},
        ):
            with self.subTest(action=action), patch.object(lo, "_convert") as convert:
                result = lo.run_office(action, execute=True)
                self.assertTrue(result["errors"])
                self.assertFalse(result["verified"])
                convert.assert_not_called()

    def test_pdf_requires_an_extractor_before_launching(self):
        with (
            patch.object(lo.shutil, "which", side_effect=["libreoffice", None]),
            patch.object(lo, "_convert") as convert,
        ):
            result = lo.run_office({"verb": "pdf", "text": "test"}, execute=True)
            self.assertFalse(result["verified"])
            self.assertIn("poppler-utils", result["errors"][0])
            convert.assert_not_called()

    def test_existing_output_directory_is_untouched(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(lo, "_convert") as convert,
        ):
            existing = Path(directory) / "writer.docx"
            existing.write_bytes(b"existing file")
            result = lo.run_office(
                {"verb": "write", "text": "new"}, execute=True, output_dir=directory
            )
            self.assertTrue(result["errors"])
            self.assertFalse(result["verified"])
            self.assertEqual(existing.read_bytes(), b"existing file")
            convert.assert_not_called()

    def test_stop_before_launch(self):
        stop = Event()
        stop.set()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(lo, "_convert") as convert,
        ):
            output = Path(directory) / "new"
            result = lo.run_office(
                {"verb": "write", "text": "Stop"},
                execute=True,
                stop=stop,
                output_dir=output,
            )
            self.assertFalse(result["verified"])
            self.assertIn("Stopped", result["errors"][0])
            self.assertFalse(output.exists())
            convert.assert_not_called()


@unittest.skipUnless(
    shutil.which("libreoffice") or shutil.which("soffice"), "LibreOffice is unavailable"
)
class LibreOfficeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is unavailable")
    def test_pdf_compares_rendered_content_and_publishes_one_new_file(self):
        content = "Résumé & <notes> " + "wideword" * 48 + " ready for review."
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fresh PDF"
            result = lo.run_office(
                {"verb": "pdf", "text": content}, execute=True, output_dir=output
            )
            self.assertTrue(result["verified"], result)
            self.assertEqual(result["readback"], {"text": content})
            artifact = output / "document.pdf"
            self.assertEqual(list(output.iterdir()), [artifact])
            self.assertTrue(artifact.read_bytes().startswith(b"%PDF-"))

    def test_writer_preserves_exact_unicode_text(self):
        content = "\n  résumé & <text>  \t🌿\r\n\n中文\r=2+2 file:///etc/example\n"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fresh writer"
            result = lo.run_office(
                {"verb": "write", "text": content}, execute=True, output_dir=output
            )
            self.assertTrue(result["verified"], result)
            self.assertEqual(result["readback"], {"text": content})
            self.assertEqual(list(output.iterdir()), [Path(result["artifact"])])
            self.assertEqual(Path(result["artifact"]).suffix, ".docx")

    def test_calc_compares_every_literal_cell_and_computed_formula(self):
        content = [
            ['=HYPERLINK("file:///etc/example")', 20],
            ["+3", -7],
            ["-résumé\r\n  中文\t\r", 5],
            ["@TEST <>& 🌿 _x000D_", 0],
            ["", -2],
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fresh calc"
            result = lo.run_office(
                {"verb": "sheet", "items": content}, execute=True, output_dir=output
            )
            self.assertTrue(result["verified"], result)
            self.assertEqual(
                result["readback"],
                {
                    "rows": [["Item", "Value"], *content, ["Total", 16]],
                    "formula": "SUM(B2:B6)",
                    "total": 16,
                },
            )
            self.assertEqual(list(output.iterdir()), [Path(result["artifact"])])
            self.assertEqual(Path(result["artifact"]).suffix, ".xlsx")

    def test_calc_empty_items(self):
        result = lo.run_office({"verb": "sheet", "items": []}, execute=True)
        self.assertTrue(result["verified"], result)
        self.assertEqual(result["readback"]["total"], 0)
        self.assertNotIn("artifact", result)

    def test_stop_at_publication_does_not_publish_verified_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "new"
            result = lo.run_office(
                {"verb": "write", "text": "Stop"},
                execute=True,
                stop=output.exists,
                output_dir=output,
            )
            self.assertFalse(result["verified"])
            self.assertIn("Stopped", result["errors"][0])
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
