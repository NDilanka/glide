"""Verify non-destructive, step-bound markup against a real disposable preview."""

import argparse
import hashlib
import time
import tkinter as tk
from pathlib import Path

from .annotations import TAG
from .check import require
from .panel import Studio


def check(args):
    root = tk.Tk()
    ui = Studio(root, args)
    ann = ui.annotations
    canvas = ui.frame

    def wait():
        deadline = time.monotonic() + 120
        while ui.stop is not None:
            root.update()
            if time.monotonic() > deadline:
                ui.cancel()
                raise TimeoutError(ui.status.get())
            time.sleep(0.02)

    def command(text):
        ann.command.set(text)
        ann.apply_button.invoke()

    def labels(kind):
        return [
            canvas.itemcget(i, "text")
            for i in canvas.find_withtag("annotation-" + kind)
            if canvas.type(i) == "text"
        ]

    def hashes(preview):
        return tuple(hashlib.sha256(step.png).hexdigest() for step in preview.review)

    try:
        ui.app.set("Directory")
        ui.sample()
        ui.plan.invoke()
        wait()
        preview = ui.preview
        require(preview and preview.steps[0][0] == "Staff", ui.status.get())
        require(ann.controls.winfo_manager() == "grid", "markup controls missing")
        original = hashes(preview)
        require(
            original == tuple(step[2] for step in preview.steps),
            "preview hashes differ",
        )
        command("Please circle that.")
        x, y, r, b = ann.rect
        (circle,) = canvas.find_withtag("annotation-circle")
        require(
            canvas.coords(circle)
            == [max(2, x - 5), max(2, y - 5), min(598, r + 5), min(398, b + 5)],
            "circle targeted wrong control",
        )
        command("point an arrow at that")
        (arrow,) = canvas.find_withtag("annotation-arrow")
        tip_x, tip_y = canvas.coords(arrow)[-2:]
        require(tip_x in (x, r) and tip_y == (y + b) / 2, "arrow target mismatch")
        command("note: Confirm the team with Rae")
        require(labels("note") == ["Confirm the team with Rae"], "note text missing")
        command("make a checklist: verify Staff; confirm Design")
        command("check item 2")
        require(
            labels("checklist") == ["☐ verify Staff\n☑ confirm Design"],
            "checklist text or state wrong",
        )
        # Passive graphics must allow any other canvas handler to receive clicks.
        clicks = []
        canvas.bind(
            "<ButtonPress-1>", lambda event: clicks.append((event.x, event.y)), add="+"
        )
        root.update()
        canvas.event_generate("<ButtonPress-1>", x=45, y=46)
        canvas.event_generate("<ButtonRelease-1>", x=45, y=46)
        require(clicks == [(45, 46)], "passive annotation consumed the click")
        command("draw ink")
        canvas.event_generate("<ButtonPress-1>", x=45, y=46)
        canvas.event_generate("<B1-Motion>", x=75, y=77)
        canvas.event_generate("<ButtonRelease-1>", x=99, y=80)
        (ink,) = canvas.find_withtag("annotation-ink")
        require(
            canvas.coords(ink) == [45, 46, 75, 77, 99, 80] and len(clicks) == 1,
            "ink tool failed",
        )
        command("remove the arrow")
        require(
            not canvas.find_withtag("annotation-arrow") and len(labels("note")) == 1,
            "selective dismissal removed other marks",
        )

        command("draw ink")
        canvas.event_generate("<ButtonPress-1>", x=50, y=50)
        ui.review_next.invoke()
        canvas.event_generate("<ButtonRelease-1>", x=65, y=65)
        require(
            not canvas.find_withtag(TAG) and not ann.inking,
            "pending stroke crossed step",
        )
        command("note: Only on step two")
        require(labels("note") == ["Only on step two"], "wrong note on second step")
        ann.dismiss_button.invoke()
        require(not canvas.find_withtag(TAG), "Dismiss button failed")
        ui.review_prev.invoke()
        require(
            len(canvas.find_withtag("annotation-ink")) == 1
            and labels("note") == ["Confirm the team with Rae"],
            "step markup did not return",
        )
        command("run the approved plan")
        require(
            ui.preview is preview and ui.stop is None and len(labels("note")) == 1,
            "annotation command reached execution",
        )
        command("dismiss annotations")
        require(
            not canvas.find_withtag(TAG) and canvas.find_withtag("review-target"),
            "dismiss also removed trusted target",
        )
        command("circle that")
        require(hashes(preview) == original, "markup altered source pixels")
        for _ in preview.steps:
            ui.review_next.invoke()
        require(
            not ann.controls.winfo_manager() and not canvas.find_withtag(TAG),
            "result retained step annotations",
        )
        planner_python = args.planner_python
        args.planner_python = Path("intentionally-unavailable-during-replay")
        ui.run.invoke()
        require(
            not ann.by_step and ann.preview is None,
            "new replay retained previous markup",
        )
        wait()
        require(
            ui.preview is None and ui.status.get().startswith("Replay matched in"),
            ui.status.get(),
        )
        args.planner_python = planner_python
        ui.app.set("Long Directory")
        ui.sample()
        ui.plan.invoke()
        wait()
        require(
            ui.preview and ui.preview.review[0].box is None,
            "expected an actual scroll step",
        )
        command("circle that")
        require(
            not canvas.find_withtag(TAG)
            and "no highlighted control" in ann.hint["text"],
            "scroll inherited a target",
        )
        command("note: The list continues")
        require(labels("note") == ["The list continues"], "could not annotate scroll")
        ui.task.set("Different instruction")
        require(
            ui.preview is None
            and not ann.by_step
            and not ann.controls.winfo_manager()
            and not canvas.find_withtag(TAG)
            and ui.run.instate(["disabled"]),
            "editing retained markup or review authority",
        )
        print(
            "PASS: scroll-step reference refusal, step note and task-edit invalidation."
        )
        print(
            "PASS: anchored circle and arrow, note, editable checklist, passive pointer handling, ink and dismissal."
        )
        print(
            "PASS: step isolation, stale gesture cancellation, unchanged screenshot hashes and one-use replay."
        )
    finally:
        ui.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("model", "planner-python", "tessdata"):
        parser.add_argument("--" + name, type=Path, required=True)
    check(parser.parse_args())
