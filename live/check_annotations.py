"""Check that the live lab displays the controls it actually delivered."""

import argparse
import hashlib
import io
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from .check import require
from .panel import DISPLAY_SIZE, Studio
from .stream import Stream


def check(args):
    root = tk.Tk()
    root.withdraw()
    ui = Studio(root, args)
    commit = Stream.commit
    delivered = []

    def observe(stream, state, index, value):
        control = state["controls"][index]
        png = stream.png
        applied = commit(stream, state, index, value)
        if applied:
            delivered.append((tuple(control["box"]), hashlib.sha256(png).hexdigest()))
        return applied

    def wait():
        deadline = time.monotonic() + 100
        while ui.stop is not None:
            root.update()
            if time.monotonic() > deadline:
                ui.cancel()
                raise TimeoutError(ui.status.get())
            time.sleep(0.025)

    try:
        ui.app.set("Directory")
        ui.sample()
        with patch.object(Stream, "commit", observe):
            ui.plan.invoke()
            wait()
        preview = ui.preview
        require(preview is not None, ui.status.get())
        require(ui.review_prev.instate(["disabled"]), "Preview did not open at step 1")
        expected = (
            "Staff",
            "Type Rae into Full name",
            "Select Design in Group",
            "Add member",
        )
        for i, (review, step, target, name) in enumerate(
            zip(preview.review, preview.steps, delivered, expected, strict=True), 1
        ):
            box, pixel_hash = target
            require(step[0] == name, f"Unexpected step {i}: {step[0]}")
            require(review.box == box, f"Step {i} highlighted the wrong control")
            require(
                hashlib.sha256(review.png).hexdigest() == pixel_hash == step[2],
                "The review edited the screenshot or showed the wrong frame",
            )
            require(
                ui.review_label["text"] == f"Step {i} of {len(expected)} · {name}",
                "Step navigation showed the wrong action",
            )
            x, y, width, height = box
            with Image.open(io.BytesIO(review.png)) as source:
                scale_x = DISPLAY_SIZE[0] / source.width
                scale_y = DISPLAY_SIZE[1] / source.height
            wanted = [
                x * scale_x,
                y * scale_y,
                (x + width) * scale_x,
                (y + height) * scale_y,
            ]
            outlines = ui.frame.find_withtag("review-target")
            require(
                bool(outlines)
                and all(ui.frame.coords(item) == wanted for item in outlines),
                "The Tk outline did not align with the selected control",
            )
            ui.review_next.invoke()

        require(ui.review_label["text"] == "Preview result", "Missing result view")
        require(ui.review_next.instate(["disabled"]), "Result allowed a further step")
        require(not ui.frame.find_withtag("review-target"), "Result retained an outline")
        ui.review_prev.invoke()
        require(
            ui.review_label["text"].endswith("Add member"),
            "Previous did not restore the final action",
        )
        args.planner_python = Path("deliberately-unavailable")
        ui.run.invoke()
        wait()
        require(ui.status.get().startswith("Replay matched in"), ui.status.get())
        require(
            not ui.frame.find_withtag("review-target")
            and not ui.review_controls.winfo_manager(),
            "Replay retained the prior review controls",
        )
        print(
            "PASS: Ordered click, text-entry and selection annotations matched "
            "the delivered controls and original screenshot hashes. Replay matched."
        )
    finally:
        ui.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("model", "planner-python", "tessdata"):
        parser.add_argument("--" + name, type=Path, required=True)
    check(parser.parse_args())
