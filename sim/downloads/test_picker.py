"""The source picker never passes a local path in a child command."""

import io
import unittest
from contextlib import redirect_stderr
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import glide_launcher

from .driver import choose_files, main


class PickerTests(unittest.TestCase):
    def test_default_filter_shows_accepted_mixed_case_extensions(self):
        with (
            TemporaryDirectory() as folder,
            patch("tkinter.Tk"),
            patch("tkinter.filedialog.askopenfilenames") as files,
            patch("tkinter.filedialog.askdirectory", return_value=folder),
        ):
            paths = [
                Path(folder) / name for name in ("Agenda.TXT", "Notes.Md", "First.tXt")
            ]
            for path in paths:
                path.write_bytes(b"Generated")
            files.return_value = tuple(map(str, paths))
            sources, _ = choose_files()
            patterns = files.call_args.kwargs["filetypes"][0][1]
            for row in sources.rows:
                self.assertTrue(any(fnmatchcase(row.filename, p) for p in patterns))
            self.assertFalse(any(fnmatchcase("Unrelated.csv", p) for p in patterns))

    def test_destination_removed_while_browser_starts_omits_paths(self):
        from .source import SourceSet

        with TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "Example original.md"
            original.write_bytes(b"Generated")
            sources = SourceSet([original])
            destination = root / "Example destination"
            destination.mkdir()
            browser = Mock()

            def launch(*_):
                destination.rename(root / "Renamed destination")
                return browser

            errors = io.StringIO()
            with (
                patch("sys.argv", ["glide", "--choose-files"]),
                patch(
                    "sim.downloads.driver.choose_files",
                    return_value=(sources, destination),
                ),
                patch("sim.downloads.driver.launch", side_effect=launch),
                patch.dict("sys.modules", {"playwright.sync_api": MagicMock()}),
                redirect_stderr(errors),
                self.assertRaises(SystemExit) as exited,
            ):
                main()
            self.assertNotEqual(exited.exception.code, 0)
            self.assertIn("selected output folder", errors.getvalue())
            for private in (str(root), destination.name, original.name):
                self.assertNotIn(private, errors.getvalue())
            browser.close.assert_called_once_with()
            self.assertEqual(original.read_bytes(), b"Generated")
            self.assertEqual(list((root / "Renamed destination").iterdir()), [])

    def test_cancelling_either_picker_does_not_read_files(self):
        for selection in ((), ("chosen.txt",)):
            with (
                self.subTest(selection=selection),
                patch("tkinter.Tk") as root,
                patch("tkinter.filedialog.askopenfilenames", return_value=selection),
                patch("tkinter.filedialog.askdirectory", return_value="") as directory,
                patch("sim.downloads.source.SourceSet") as reader,
            ):
                self.assertIsNone(choose_files())
                self.assertEqual(directory.call_count, int(bool(selection)))
                reader.assert_not_called()
                root.return_value.destroy.assert_called_once()

    def test_two_selections_read_only_the_chosen_sources(self):
        with (
            TemporaryDirectory() as folder,
            patch("tkinter.Tk") as root,
            patch("tkinter.filedialog.askopenfilenames") as files,
            patch("tkinter.filedialog.askdirectory", return_value=folder),
            patch("tkinter.messagebox.showerror") as error,
        ):
            source = Path(folder) / "First report.md"
            source.write_bytes(b"# Only this")
            files.return_value = (str(source),)
            sources, output = choose_files()
            self.assertEqual(output, Path(folder))
            self.assertEqual(len(sources.rows), 1)
            self.assertEqual(sources.read(sources.rows[0]), b"# Only this")
            self.assertEqual(list(output.iterdir()), [source])
            error.assert_not_called()
            files.return_value = (str(source), str(source))
            self.assertIsNone(choose_files())
            error.assert_called_once()
            self.assertNotIn(source.name, str(error.call_args))
            self.assertEqual(root.return_value.destroy.call_count, 2)

    def test_launcher_requires_the_separate_picker_choice(self):
        args = SimpleNamespace(edge=True)
        ready = Mock()
        ready.available.return_value = True
        practice = glide_launcher.panel_command(args, ready, "downloads")
        selected = glide_launcher.panel_command(
            args, ready, "downloads", choose_files=True
        )
        self.assertNotIn("--choose-files", practice)
        self.assertEqual(
            selected[2:], ["-m", "sim.downloads.driver", "--choose-files", "--edge"]
        )
        with self.assertRaises(ValueError):
            glide_launcher.panel_command(args, ready, "web", choose_files=True)
