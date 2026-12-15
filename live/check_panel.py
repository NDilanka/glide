"""Invisible end-to-end approval test of the interactive live panel."""

import argparse
import time
import tkinter as tk
from pathlib import Path

from .panel import Studio


def check(args):
    root = tk.Tk()
    root.withdraw()
    ui = Studio(root, args)

    def wait():
        deadline = time.monotonic() + 100
        while ui.stop is not None:
            root.update()
            if time.monotonic() > deadline:
                ui.cancel()
                raise TimeoutError("Timed out")
            time.sleep(0.025)

    try:
        ui.plan.invoke()
        ui.cancel_button.invoke()
        wait()
        if ui.preview or ui.status.get() != "Stopped.":
            raise RuntimeError("Stop failed")
        ui.plan.invoke()
        wait()
        first = ui.preview
        if not first:
            raise RuntimeError(ui.status.get())
        ui.task.set("Pin the Fern note")
        if ui.preview is not None or str(ui.run["state"]) != "disabled":
            raise RuntimeError("Edit did not revoke preview")
        ui.app.set("Directory")
        ui.sample()
        ui.plan.invoke()
        wait()
        if not ui.preview or [step[0] for step in ui.preview.steps] != [
            "Staff",
            "Type Rae into Full name",
            "Select Design in Group",
            "Add member",
        ]:
            raise RuntimeError(ui.status.get())
        # A replay should never ask a new model to reinterpret the approval.
        args.planner_python = Path("deliberately-unavailable")
        ui.run.invoke()
        wait()
        if (
            ui.preview
            or not ui.status.get().startswith("Replay matched in")
            or str(ui.run["state"]) != "disabled"
        ):
            raise RuntimeError(ui.status.get())
        print(ui.status.get().split(".")[0])
        print("PASS: Stop, edits, fresh-context replay, one-use review")
    finally:
        root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--edge", action="store_true")
    for name in ("model", "planner-python", "tessdata"):
        parser.add_argument("--" + name, type=Path, required=True)
    check(parser.parse_args())
