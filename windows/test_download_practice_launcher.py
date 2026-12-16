"""Check the offline batch entry points without starting Windows or a browser."""

import unittest
from pathlib import Path, PureWindowsPath

from eval.check_review_host import GROUPS

WINDOWS = Path(__file__).resolve().parent
ROOT = WINDOWS.parent


class DownloadPracticeLauncherTests(unittest.TestCase):
    def setUp(self):
        self.start = self._lines("Start-Download-Practice.cmd")
        self.check = self._lines("Check-Local-Files.cmd")
        self.choose = self._lines("Choose-Local-Files.cmd")
        self.discovery = self._lines("_Find-Download-Python.cmd")

    def _lines(self, filename):
        raw = (WINDOWS / filename).read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        return [line.strip() for line in raw.decode("ascii").splitlines()]

    def test_both_runtime_paths_only_open_the_typed_edge_practice(self):
        self.assertEqual(
            [line for line in self.start if " -m " in line],
            [
                "py -3 -B -m sim.downloads.driver --edge",
                '"%RUNTIME%" -B -m sim.downloads.driver --edge',
            ],
        )

    def test_launchers_share_local_discovery_and_accept_no_arguments(self):
        for launcher in (self.start, self.check, self.choose):
            self.assertIn('cd /d "%~dp0.." || goto incomplete', launcher)
            self.assertEqual(
                [line for line in launcher if line.startswith("call ")],
                [r'call "windows\_Find-Download-Python.cmd" || goto prerequisites'],
            )
        for lines in (self.start, self.check, self.choose, self.discovery):
            self.assertNotRegex("\n".join(lines), r"%(?:\*|(?:~[a-zA-Z]*)?[1-9])")
        for setting in (
            'set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"',
            'set "PYLAUNCHER_ALLOW_INSTALL="',
            'set "PYLAUNCHER_ALWAYS_INSTALL="',
        ):
            self.assertIn(setting, self.discovery)
        self.assertIn(
            r'set "CANDIDATE=%VIRTUAL_ENV%\Scripts\python.exe"', self.discovery
        )
        self.assertIn('py -3 -B -c "%PROBE%" >nul 2>&1', self.discovery)
        self.assertIn('"%CANDIDATE%" -B -c "%PROBE%" >nul 2>&1', self.discovery)
        self.assertTrue(any("WindowsApps" in line for line in self.discovery))

    def test_extracted_runtime_and_local_prerequisites_are_checked(self):
        for filename in ("driver.py", "desk.html", "desk.js"):
            path = PureWindowsPath("sim", "downloads", filename)
            self.assertIn(f'if not exist "{path}" goto incomplete', self.start)
            self.assertIn(f'if not exist "{path}" goto incomplete', self.choose)
            self.assertTrue(ROOT.joinpath(*path.parts).is_file())
        self.assertIn(
            r'if not exist "sim\downloads\source.py" goto incomplete', self.choose
        )
        self.assertTrue((ROOT / "sim" / "downloads" / "source.py").is_file())
        self.assertIn(
            r'if not exist "eval\check_review_host.py" goto incomplete', self.check
        )
        self.assertTrue((ROOT / "eval" / "check_review_host.py").is_file())
        self.assertIn(":prerequisites", self.start)
        self.assertIn(":prerequisites", self.check)
        self.assertIn(":prerequisites", self.choose)

    def test_only_the_explicit_chooser_uses_tk_and_the_file_picker(self):
        launcher = "-B -m sim.downloads.driver --choose-files --edge"
        self.assertEqual(
            [line for line in self.choose if " -m " in line],
            [f"py -3 {launcher}", f'"%RUNTIME%" {launcher}'],
        )
        probe = "GLIDE_DOWNLOAD_REQUIRE_TK"
        self.assertIn(f'set "{probe}=1"', self.choose)
        self.assertIn(
            f'if defined {probe} set "PROBE=from tkinter import Tcl; Tcl(); %PROBE%"',
            self.discovery,
        )
        for launcher in (self.start, self.check):
            self.assertIn(f'set "{probe}="', launcher)
            self.assertFalse(any("--choose-files" in line for line in launcher))

    def test_file_checks_only_run_the_generated_headless_group(self):
        runner = r"-B -S eval\check_review_host.py --group files --edge"
        self.assertEqual(
            [line for line in self.check if " -B " in line],
            [f"py -3 {runner}", f'"%RUNTIME%" {runner}'],
        )
        self.assertEqual(
            [step.name for step in GROUPS["files"]],
            ["downloads", "pointer", "portable", "pause", "selected", "guidance"],
        )
        self.assertTrue(all(not step.models for step in GROUPS["files"]))
        self.assertFalse(any("--choose-files" in line for line in self.check))
        self.assertIn("if errorlevel 0 if not errorlevel 1 goto verified", self.check)
        self.assertIn("echo Verified all 6 generated file checks.", self.check)
        self.assertEqual(
            self.check[self.check.index(":verified") + 3 :][:2], ["pause", "exit /b 0"]
        )
        self.assertEqual(self.check[-3:], [":failed", "pause", "exit /b 1"])


if __name__ == "__main__":
    unittest.main()
