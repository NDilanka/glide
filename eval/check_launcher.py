"""Exercise the chooser with withdrawn Tk roots and disposable browser checks."""

import json
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import glide_launcher as launcher

CHILD = """
import json
import runpy
import sys
import tkinter as tk
from pathlib import Path
from voice import VoiceSession
from voice.speech import SpeechOutput

def unexpected_audio(*args, **kwargs):
    raise AssertionError('Opening a panel must not start audio')

def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)

VoiceSession.start = SpeechOutput.speak = unexpected_audio
original = tk.Tk

class HiddenRoot(original):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.withdraw()

    def mainloop(self, n=0):
        checks = [widget.cget('text') for widget in descendants(self)
                  if widget.winfo_class() in ('Checkbutton', 'TCheckbutton')]
        has_audio = any('microphone' in text or 'voice Stop' in text for text in checks)
        assert ('--speech-model' in sys.argv) == has_audio, checks
        if '--no-spoken-status' in sys.argv:
            assert has_audio and 'Speak status' not in checks
        print(json.dumps({'title': self.title(), 'audio_controls': has_audio}), flush=True)
        self.after(50, self.destroy)
        return super().mainloop(n)

tk.Tk = HiddenRoot
sys.argv = sys.argv[1:]
if sys.argv[0] == 'run-module':
    module = sys.argv.pop(1)
    runpy.run_module(module, run_name='__main__', alter_sys=True)
else:
    sys.path.insert(0, str(Path(sys.argv[0]).parent))
    runpy.run_path(sys.argv[0], run_name='__main__')
"""


def main():
    args = launcher.arguments()
    root = tk.Tk()
    root.withdraw()
    opened = {}

    def open_hidden(settings, readiness, panel, *, choose_files=False):
        command = launcher.panel_command(settings, readiness, panel, choose_files=choose_files)
        if panel in ("workbench", "web", "conversation", "steering", "downloads"):
            module = {
                "workbench": "native.workbench.workbench",
                "web": "native.web_control.driver",
                "conversation": "duplex.room",
                "steering": "duplex.steer",
                "downloads": "sim.downloads.driver",
            }[panel]
            assert command[2:4] == ["-m", module]
            if panel == "downloads":
                assert "--folder" not in command and "--output-dir" not in command
                assert ("--choose-files" in command) == choose_files
                assert "--source-file" not in command
                if choose_files:
                    command.remove("--choose-files")
                voiced = "--speech-model" in command
                assert voiced == ("--question-model" in command)
                assert not voiced or settings.voice_web
                if choose_files:
                    # Never open a user's picker during unattended verification.
                    command = [*command[:3], "sim.downloads.check_selected"]
                    if settings.edge:
                        command.append("--edge")
                else:
                    command[3] = (
                        "sim.downloads.check_voice" if voiced else "sim.downloads.check"
                    )
            else:
                command.extend(
                    [
                        "--verify-voice"
                        if panel == "web" and settings.voice_web
                        else "--verify",
                        "--headless",
                    ]
                )
            child = subprocess.Popen(
                command,
                cwd=launcher.ROOT,
                env=launcher.environment(settings),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            opened[panel] = child
            return child
        if panel == "observer":
            assert command[2:4] == ["-m", "observer.window"]
            assert "--model" not in command and "--speech-model" not in command
            command[3] = "observer.check"
            child = subprocess.Popen(
                command,
                cwd=launcher.ROOT,
                env=launcher.environment(settings),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            opened[panel] = child
            return child
        start = command[2:]
        if start[0] == "-m":
            start = ["run-module", *start[1:]]
        child = subprocess.Popen(
            [*command[:2], "-c", CHILD, *start],
            cwd=launcher.ROOT,
            env=launcher.environment(settings),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        opened[panel] = child
        return child

    try:
        window = launcher.Launcher(root, args)
        deadline = time.monotonic() + 65
        while window.readiness is None and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        if window.readiness is None:
            raise RuntimeError(
                "Launcher did not finish checking the local installation"
            )
        assert not window.children, "The chooser launched a panel without a user action"
        root.update_idletasks()
        assert root.winfo_reqheight() <= root.winfo_screenheight() - 48
        expected = {
            panel for panel in launcher.PANELS if window.readiness.available(panel)
        }
        if not expected:
            raise RuntimeError(window.setup.get())
        # Exercise one selection at a time to avoid contention between four
        # independent browser processes on lower-memory desktops.
        results = {}
        with patch.object(launcher, "start_panel", side_effect=open_hidden):
            for panel, button in window.buttons.items():
                if panel not in expected:
                    assert button.instate(["disabled"])
                    continue
                if button.instate(["disabled"]):
                    raise RuntimeError(window.setup.get())
                button.invoke()
                child = opened[panel]
                stdout, stderr = child.communicate(timeout=75)
                if child.returncode:
                    raise RuntimeError(f"{panel} could not open\n{stderr}")
                results[panel] = json.loads(stdout)
                if panel == "web" and args.voice_web:
                    assert results[panel]["toolbar_verified"]
                    assert results[panel]["clicks_before_approval"] == 0
                    assert results[panel]["clicks_after_approval"] == 1
                elif panel in ("web", "conversation"):
                    assert results[panel]["passed"]
                elif panel == "steering":
                    assert (
                        results[panel]["repair_on_window"]
                        and results[panel]["tracks_ended"]
                    )
                elif panel == "workbench":
                    assert (
                        results[panel]["verified"]
                        and results[panel]["held_button_released"]
                    )
                elif panel == "observer":
                    assert results[panel]["stop_discards_late_reply"]
                elif panel == "downloads":
                    report = results[panel]
                    assert window.choose_files.instate(["disabled"])
                    if "files_saved" in report:
                        assert report["files_before_corrected_save"] == 0
                        assert report["files_saved"] == 1
                        assert report["manual_veto"] and report["capture_closed"]
                    else:
                        assert report["files_published"] == 1
                        assert report["correct_destination_only"]
                        assert report["independent_bytes_checked"]
                    window.poll()
                    assert not window.choose_files.instate(["disabled"])
                    window.choose_files.invoke()
                    assert button.instate(["disabled"])
                    selected = opened[panel]
                    stdout, stderr = selected.communicate(timeout=60)
                    if selected.returncode:
                        raise RuntimeError(f"File selection failed\n{stderr}")
                    copy = json.loads(stdout)
                    assert copy["saved"] == 2 and copy["host_only_content"] and copy["originals_intact"]
                    assert copy["row_review"] and copy["paused_row_requires_approval"]
                    report["selected_files_check"] = copy
                elif panel == "live":
                    assert "Live lab" in results[panel]["title"]
                else:
                    assert results[panel]["title"] == "Glide"
        assert set(results) == expected, window.status.get()
        print(
            json.dumps(
                {"panels": results, "setup": window.setup.get()}, ensure_ascii=True
            )
        )
    finally:
        for child in opened.values():
            if child.poll() is None:
                child.kill()
                child.wait()
        root.destroy()


if __name__ == "__main__":
    main()
