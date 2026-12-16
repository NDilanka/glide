"""Exercise Glide's real launcher finder on a newly allocated private Tk display."""

import json
import os
import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from PIL import ImageGrab

from . import finder


def check():
    from glide_launcher import PANELS, Launcher

    root = tk.Tk()
    ready = SimpleNamespace(
        model=False, speech=False, errors=(), controller=True, downloads=True,
        available=lambda panel: panel != "steering",
    )
    try:
        with patch("glide_launcher.inspect", return_value=ready), patch("glide_launcher.start_panel") as launches:
            launcher = Launcher(root, SimpleNamespace())
            guide = launcher.finder
            def wait(condition):
                end = monotonic() + 2
                while not condition():
                    assert monotonic() < end
                    root.update()
                    sleep(.005)
                root.update()
            root.update()
            root.focus_force()
            wait(lambda: launcher.readiness is ready)
            initial = (root.winfo_width(), root.winfo_height())
            assert initial[0] <= 800 and initial[1] <= 600
            targets = (*launcher.buttons.values(), launcher.choose_files)
            assert len(launcher.buttons) == len(PANELS) == 8
            assert all(b.winfo_viewable() for b in targets)

            def rgb(button):
                frame = button.master
                x,y = frame.winfo_rootx()+1, frame.winfo_rooty()+1
                return ImageGrab.grab(bbox=(x,y,x+1,y+1), xdisplay=root.winfo_screen()).getpixel((0,0))[:3]

            def enter(request):
                guide.entry.delete(0, "end")
                guide.entry.insert(0, request)
                guide.entry.event_generate("<Return>")
                root.update()
            original_pixels = {button: rgb(button) for button in targets}
            color = tuple(bytes.fromhex(finder.COLOR[1:]))
            assert all(pixel != color for pixel in original_pixels.values())
            commands = [btn.cget("command") for btn in targets]
            states = [btn.instate(["disabled"]) for btn in targets]
            previous = launcher.buttons["observer"]
            previous.focus_set()
            root.update()
            previous.event_generate("<Control-f>")
            root.update()
            assert root.focus_get() == guide.entry
            for target, name in (
                (launcher.buttons["steering"], "Where is Voice steering?"),
                (launcher.choose_files, "Choose files"),
                (launcher.buttons["downloads"], "Practice downloads"),
                (launcher.choose_files, "Find Voice steering, actually Choose files"),
            ):
                enter(name)
                assert guide.marked is target and root.focus_get() == guide.entry
                assert rgb(target) == color
                assert all(rgb(b) == original_pixels[b] for b in targets if b is not target)
                assert [btn.cget("command") for btn in targets] == commands
                assert [btn.instate(["disabled"]) for btn in targets] == states
            guide.entry.insert("end","!")
            root.update()
            assert guide.marked is None and rgb(launcher.choose_files) == original_pixels[launcher.choose_files]
            for text in (
                "Find Voice steering or Choose files", "Do not show Voice steering",
                "Someone told me to show Voice steering", "Click Choose files", "unknown",
            ):
                enter(text)
                assert guide.marked is None and all(rgb(b)==original_pixels[b] for b in targets)
            guide.entry.event_generate("<Escape>")
            root.update()
            assert not guide.opened and root.focus_get() == previous
            assert (root.winfo_width(), root.winfo_height()) == initial

            guide.opener.invoke()
            root.update()
            enter("Choose files")
            launcher.choose_files.state(["disabled"])
            wait(lambda: guide.marked is None)
            assert launcher.choose_files.instate(["disabled"])
            enter("Where is Voice steering?")
            other = tk.Toplevel(root)
            other.geometry("150x80+835+500")
            other.focus_force()
            wait(lambda: guide.marked is None)
            other.destroy()
            root.focus_force()
            guide.entry.focus_set()
            root.update()
            with patch.object(finder, "DURATION", .12):
                enter("Practice downloads")
                assert rgb(launcher.buttons["downloads"]) == color
                wait(lambda: guide.marked is None)
            assert rgb(launcher.buttons["downloads"]) == original_pixels[launcher.buttons["downloads"]]
            enter("Choose files")
            stop = next(w for w in guide.entry.master.winfo_children() if w.winfo_class() == "TButton" and w.cget("text") == "Stop")
            stop.invoke()
            root.update()
            assert not guide.opened and guide.query.get() == ""
            assert all(rgb(b)==original_pixels[b] for b in targets)
            launches.assert_not_called()
            return {
                "synthetic": True, "private_xvfb": True, "panels": len(PANELS),
                "closed_finder_dimensions_px": initial, "visible_target_buttons": len(targets),
                "measured_unique_marks": 4, "abstentions": 5,
                "disabled_state_preserved": True, "focus_restored": True,
                "edit_stop_escape_and_timeout_cleared": True, "changed_state_and_blur_cleared": True,
                "panels_opened": launches.call_count,
            }
    finally:
        root.destroy()


def main():
    from native.writer_x11.session import private_display

    if not __debug__:
        raise RuntimeError("Run the check with assertions enabled.")
    with TemporaryDirectory(prefix="glide-finder-") as tmp, private_display(Path(tmp)) as private:
        with patch.dict(os.environ, private.env, clear=True):
            receipt = check()
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
