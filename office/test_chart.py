"""Verify native chart export and fail-closed content checks."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from office import lo


class ChartTests(unittest.TestCase):
    def test_preview_and_invalid_chart_inputs_never_invoke_calc(self):
        with patch.object(lo, "_convert") as convert:
            preview = lo.run_office({"verb": "chart", "items": [["Pens", 7]]})
            self.assertEqual(preview, {"app": "calc", "verified": False, "errors": []})
            for invalid in (
                [],
                [["Pens", True]],
                [["=formula", 7]],
                [["Ink", 2], ["INK", 0]],
            ):
                result = lo.run_office(
                    {"verb": "chart", "items": invalid}, execute=True
                )
                self.assertFalse(result["verified"])
                self.assertTrue(result["errors"])
            convert.assert_not_called()

    @unittest.skipUnless(
        shutil.which("libreoffice") or shutil.which("soffice"),
        "LibreOffice is unavailable",
    )
    def test_real_calc_embeds_chart_from_only_the_approved_cells(self):
        rows = [["Pens", 7], ["Ink", -2], ["Café & <orders>", 0]]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "fresh"
            result = lo.run_office(
                {"verb": "chart", "items": rows}, execute=True, output_dir=output
            )
            self.assertTrue(result["verified"], result)
            artifact = output / "chart.xlsx"
            self.assertEqual(list(output.iterdir()), [artifact])
            self.assertEqual(
                result["readback"],
                {
                    "rows": [["Item", "Value"], *rows],
                    "chart": "bar",
                    "categories": "Items!$A$2:$A$4",
                    "values": "Items!$B$2:$B$4",
                },
            )

    def test_incorrect_chart_cache_or_reference_blocks_publication(self):
        items = [["Pens", 7], ["Ink", 2]]
        for source, altered in (
            (b"<c:v>7</c:v>", b"<c:v>8</c:v>"),
            (b"Items!$B$2:$B$3", b"Other!$B$2:$B$3"),
            (b'<c:barDir val="bar"/>', b'<c:barDir val="col"/>'),
        ):
            with (
                self.subTest(altered=altered),
                tempfile.TemporaryDirectory() as directory,
            ):
                parent = Path(directory)
                fresh = parent / "fresh"

                def tamper(
                    executable,
                    workbook,
                    scratch,
                    export_filter,
                    stop,
                    source=source,
                    altered=altered,
                ):
                    with (
                        ZipFile(workbook) as original,
                        ZipFile(scratch / "chart.xlsx", "x") as copy,
                    ):
                        for path in original.namelist():
                            data = original.read(path)
                            if path == "xl/charts/chart1.xml":
                                self.assertIn(source, data)
                                data = data.replace(source, altered)
                            copy.writestr(path, data)

                with (
                    patch.object(lo.shutil, "which", return_value="libreoffice"),
                    patch.object(lo, "_convert", side_effect=tamper),
                ):
                    report = lo.run_office(
                        {"verb": "chart", "items": items},
                        execute=True,
                        output_dir=fresh,
                    )
                self.assertFalse(report["verified"], report)
                self.assertIn("chart", report["errors"][0].casefold())
                self.assertFalse(fresh.exists())


if __name__ == "__main__":
    unittest.main()
