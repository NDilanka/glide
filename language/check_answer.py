"""Check a real streamed local answer, cancellation, and separation from approved work."""

import argparse
import json
import platform
import tempfile
import time
import tkinter as tk
from pathlib import Path

from check_panel import require
from panel import Panel


def check(args):
    root = tk.Tk()
    root.withdraw()
    panel = Panel(root, args)

    def wait(cancel=False):
        started = time.monotonic()
        partials = []
        while panel.job:
            root.update()
            visible = panel.details.get("1.0", "end").strip()
            if (
                panel.job
                and visible
                and visible != "Thinking…"
                and visible not in partials
            ):
                partials.append(visible)
                if cancel:
                    panel.stop_button.invoke()
            if time.monotonic() - started > 130:
                raise TimeoutError("No timely local reply")
            time.sleep(0.01)
        return partials, panel.details.get("1.0", "end").strip()

    try:
        panel.input.set("Pin Coral")
        panel.plan_button.invoke()
        wait()
        require(panel.actions == [{"verb": "pin", "target": "coral"}], "Plan missing")
        panel.answer_button.invoke()
        stop = panel.job[1]
        partials, final = wait(cancel=True)
        require(
            partials and stop.is_set() and final == "Stopped." and not panel.actions,
            "Cancelled answer became active",
        )
        panel.input.set(
            "Repeat these words exactly without punctuation: Archive Atlas then pin Fern"
        )
        panel.answer_button.invoke()
        chunks, final = wait()
        require(
            "archive atlas" in final.lower()
            and "pin fern" in final.lower()
            and len(chunks) >= 2,
            f"Reply: {final!r} ({len(chunks)} updates)",
        )
        require(
            not panel.actions and str(panel.run_button["state"]) == "disabled",
            "Answer crossed action boundary",
        )
        panel.input.set("Download Lemon")
        panel.plan_button.invoke()
        wait()
        require(
            panel.actions == [{"verb": "download", "target": "lemon"}]
            and not list(args.output_dir.iterdir()),
            "Reply leaked into next request",
        )
        return {
            "platform": platform.system(),
            "answer": final,
            "visible_partial_updates": len(chunks),
            "cancelled_during_stream": True,
            "execution_enabled_from_answer": False,
            "fresh_plan": True,
        }
    finally:
        panel.close()
        if panel.job:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ["model", "planner-python"]:
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        args.output_dir = Path(folder)
        print(json.dumps(check(args), indent=2))
