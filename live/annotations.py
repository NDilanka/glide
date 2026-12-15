"""Editable annotations on the review canvas of a single disposable preview."""

import re
import tkinter as tk
from dataclasses import dataclass, replace
from tkinter import ttk

TAG = "review-annotation"
ACCENT = "#ffbd55"
INK = "#8fe4ee"


@dataclass(frozen=True)
class Mark:
    kind: str
    text: str = ""
    items: tuple[tuple[str, bool], ...] = ()
    points: tuple[float, ...] = ()


def parse(instruction):
    text = " ".join(instruction.split()).strip()
    if not text or len(text) > 300:
        raise ValueError("Enter a review annotation up to 300 characters.")
    text = re.sub(r"^please\s+", "", text, flags=re.IGNORECASE)
    cmd = text.casefold().rstrip(".!")
    target = r"(?:that|this|the highlighted (?:control|button)|the target)"
    if re.fullmatch(rf"(?:circle|draw a circle (?:around|on)) {target}", cmd):
        return Mark("circle")
    if re.fullmatch(
        rf"(?:(?:draw |point |add )?(?:an? )?arrow (?:to|at)|point (?:at|to)) {target}",
        cmd,
    ):
        return Mark("arrow")
    if cmd in ("draw ink", "draw freehand", "ink", "start drawing"):
        return Mark("ink")
    if cmd in (
        "dismiss",
        "clear",
        "dismiss annotations",
        "clear annotations",
        "clear all annotations",
        "dismiss all annotations",
        "remove annotations",
        "remove all annotations",
    ):
        return Mark("dismiss")
    removed = re.fullmatch(
        r"(?:remove|dismiss) (?:the |last )?(circle|arrow|note|checklist|ink)", cmd
    )
    if removed:
        return Mark("remove", removed[1])
    if cmd in (
        "undo",
        "dismiss last",
        "dismiss that",
        "remove that",
        "remove last annotation",
    ):
        return Mark("undo")
    toggle = re.fullmatch(r"(check|uncheck) (?:item )?([1-5])", cmd)
    if toggle:
        return Mark(toggle[1], toggle[2])
    note = re.fullmatch(
        r"(?:(?:add|write) (?:a )?)?note(?:\s*:\s*|\s+(?:(?:saying|that says)\s+)?)(.+)",
        text,
        re.IGNORECASE,
    )
    if note:
        if len(note[1]) > 100:
            raise ValueError("Keep each note to 100 characters.")
        return Mark("note", note[1])
    checklist = re.fullmatch(
        r"(?:(?:make|add) (?:a )?)?checklist(?:\s*:\s*|\s+)(.+)", text, re.IGNORECASE
    )
    if checklist:
        items = [item.strip() for item in re.split("[;,]", checklist[1])]
        if not 1 <= len(items) <= 5 or any(
            not item or len(item) > 42 for item in items
        ):
            raise ValueError(
                "Enter one to five checklist items, up to 42 characters each, separated by semicolons."
            )
        return Mark("checklist", items=tuple((item, False) for item in items))
    raise ValueError(
        "Try “circle that”, “point to that”, “note: …”, “checklist: …”, or “draw ink”."
    )


class ReviewAnnotations:
    def __init__(self, parent, canvas, size):
        self.canvas, self.size = canvas, size
        self.preview = self.index = self.rect = None
        self.by_step = {}
        self.inking = False
        self.stroke = None
        self.controls = ttk.Frame(parent)
        ttk.Label(self.controls, text="Annotate step").pack(side="left", padx=4)
        self.command = tk.StringVar(parent)
        self.entry = ttk.Combobox(
            self.controls,
            width=31,
            textvariable=self.command,
            values=(
                "Circle that",
                "Point an arrow at that",
                "Note: Check the label",
                "Checklist: Read label; verify result",
                "Draw ink",
                "Remove last annotation",
            ),
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=4)
        self.entry.bind("<Return>", lambda _: self.apply())
        self.apply_button = ttk.Button(self.controls, text="Apply", command=self.apply)
        self.apply_button.pack(side="left", padx=3)
        self.dismiss_button = ttk.Button(
            self.controls, text="Dismiss", command=self.dismiss
        )
        self.dismiss_button.pack(side="left", padx=3)
        self.hint = ttk.Label(parent, wraplength=size[0])
        canvas.bind("<ButtonPress-1>", self._begin, add="+")
        canvas.bind("<B1-Motion>", self._move, add="+")
        canvas.bind("<ButtonRelease-1>", self._finish, add="+")

    def hide(self):
        self.index = self.rect = None
        self._end_ink()
        self.canvas.delete(TAG)
        self.command.set("")
        self.controls.grid_remove()
        self.hint.grid_remove()

    def reset(self):
        self.hide()
        self.preview = None
        self.by_step.clear()

    def show(self, preview, index, rect):
        if self.preview is not preview:
            self.reset()
            self.preview = preview
        else:
            self.hide()
        self.index, self.rect = index, rect
        self.controls.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        self._draw()

    def _message(self, text):
        self.hint.configure(text=text)
        self.hint.grid(row=10, column=0, columnspan=2, sticky="w", padx=4)

    def apply(self):
        if self.index is None:
            return
        try:
            mark = parse(self.command.get())
            self._end_ink()
            marks = self.by_step.setdefault(self.index, [])
            if mark.kind == "dismiss":
                self.dismiss()
                return
            if mark.kind == "undo":
                if marks:
                    marks.pop()
            elif mark.kind == "remove":
                pos = next(
                    (
                        i
                        for i in reversed(range(len(marks)))
                        if marks[i].kind == mark.text
                    ),
                    None,
                )
                if pos is None:
                    raise ValueError(f"No {mark.text} annotation on this step.")
                marks.pop(pos)
            elif mark.kind in ("check", "uncheck"):
                pos = next(
                    (
                        i
                        for i in reversed(range(len(marks)))
                        if marks[i].kind == "checklist"
                    ),
                    None,
                )
                idx = int(mark.text) - 1
                if pos is None or idx >= len(marks[pos].items):
                    raise ValueError(
                        "Choose an item in the latest checklist on this step."
                    )
                items = list(marks[pos].items)
                items[idx] = (items[idx][0], mark.kind == "check")
                marks[pos] = replace(marks[pos], items=tuple(items))
            elif len(marks) >= 16:
                raise ValueError("Dismiss an annotation before adding another.")
            elif mark.kind == "ink":
                self.inking = True
                self.dismiss_button.state(["!disabled"])
                self.canvas.configure(cursor="crosshair")
                self.command.set("")
                self._message("Drag on the preview to draw one stroke.")
                return
            else:
                if mark.kind in ("circle", "arrow") and self.rect is None:
                    raise ValueError("This step has no highlighted control.")
                marks.append(mark)
                # Keep every note visible without obscuring the entire frame.
                if mark.kind in ("note", "checklist") and not self._draw():
                    marks.pop()
                    self._draw()
                    raise ValueError(
                        "There is no room for another note or checklist on this step."
                    )
            self.command.set("")
            self.hint.grid_remove()
            self._draw()
        except ValueError as exc:
            self._draw()
            self._message(str(exc))

    def dismiss(self):
        if self.index is None:
            return
        self.by_step.pop(self.index, None)
        self._end_ink()
        self.command.set("")
        self.hint.grid_remove()
        self._draw()

    def _end_ink(self):
        self.inking = False
        self.stroke = None
        self.canvas.configure(cursor="")
        self.canvas.delete("ink-draft")

    def _point(self, event):
        w, h = self.size
        return max(2, min(w - 2, event.x)), max(2, min(h - 2, event.y))

    def _begin(self, event):
        if not self.inking:
            return None
        self.stroke = [*self._point(event)]
        return "break"

    def _move(self, event):
        if self.stroke is None:
            return None
        point = self._point(event)
        if len(self.stroke) < 1024 and point != tuple(self.stroke[-2:]):
            self.stroke.extend(point)
            self.canvas.delete("ink-draft")
            self.canvas.create_line(
                *self.stroke, fill=INK, width=3, capstyle="round", tags="ink-draft"
            )
        return "break"

    def _finish(self, event):
        if self.stroke is None:
            return None
        self._move(event)
        if len(self.stroke) == 2:
            x, y = self.stroke
            self.stroke.extend((x + 0.1, y + 0.1))
        self.by_step[self.index].append(Mark("ink", points=tuple(self.stroke)))
        self._end_ink()
        self.hint.grid_remove()
        self._draw()
        return "break"

    def _draw(self):
        c = self.canvas
        c.delete(TAG)
        marks = self.by_step.get(self.index, [])
        self.dismiss_button.state(
            ["!disabled"] if marks or self.inking else ["disabled"]
        )
        w, h = self.size
        card_x = (
            w - 208
            if self.rect is None or (self.rect[0] + self.rect[2]) / 2 < w / 2
            else 8
        )
        card_y = 8
        for mark in marks:
            tags = (TAG, "annotation-" + mark.kind)
            if mark.kind == "circle":
                x, y, r, b = self.rect
                c.create_oval(
                    max(2, x - 5),
                    max(2, y - 5),
                    min(w - 2, r + 5),
                    min(h - 2, b + 5),
                    outline=ACCENT,
                    width=3,
                    tags=tags,
                )
            elif mark.kind == "arrow":
                x, y, r, b = self.rect
                left = x > w - r
                tip = (x if left else r, (y + b) / 2)
                start = (
                    max(4, x - 50) if left else min(w - 4, r + 50),
                    tip[1] + (-32 if tip[1] > h / 2 else 32),
                )
                c.create_line(
                    *start,
                    *tip,
                    arrow="last",
                    arrowshape=(12, 15, 6),
                    fill=ACCENT,
                    width=3,
                    tags=tags,
                )
            elif mark.kind == "ink":
                c.create_line(
                    *mark.points, fill=INK, width=3, capstyle="round", tags=tags
                )
            else:
                text = (
                    mark.text
                    if mark.kind == "note"
                    else "\n".join(
                        ("☑ " if checked else "☐ ") + item
                        for item, checked in mark.items
                    )
                )
                label = c.create_text(
                    card_x + 8,
                    card_y + 6,
                    text=text,
                    anchor="nw",
                    width=184,
                    fill="#173c34",
                    font=("TkDefaultFont", 10),
                    tags=tags,
                )
                box = c.bbox(label)
                bottom = box[3] + 6
                if bottom > h - 5:
                    return False
                card = c.create_rectangle(
                    card_x,
                    card_y,
                    card_x + 200,
                    bottom,
                    fill="#fff5d6",
                    outline="#a67427",
                    tags=tags,
                )
                c.tag_lower(card, label)
                card_y = bottom + 5
        return True
