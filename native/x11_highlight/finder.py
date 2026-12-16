"""Locate a button owned by the Glide launcher without activating or focusing it."""

import tkinter as tk
import unicodedata
from tkinter import ttk
from time import monotonic

from duplex.steer_typed import typed

COLOR = "#c93580"
DURATION = 4.0


def framed_button(parent, *, text, command, padx=0):
    # A permanent margin makes the mark visible across native ttk themes.
    # Only its color changes. The button keeps its original bindings and state.
    background = ttk.Style(parent).lookup("TFrame", "background") or parent.winfo_toplevel().cget("background")
    frame = tk.Frame(parent, borderwidth=0, highlightthickness=0, background=background)
    frame.pack(side="left", padx=padx)
    button = ttk.Button(frame, text=text, command=command)
    button.pack(padx=3, pady=3)
    return button


def _key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def locate(request, choices):
    """Resolve a unique panel or button name against only the supplied choices."""
    if not isinstance(request, str) or len(request) > 256 or not request.isprintable():
        return None
    names = {}
    for button, aliases in choices:
        for name in aliases:
            key = _key(name)
            if key:
                names.setdefault(key, set()).add(button)
    selected = _key(request)
    if selected not in names:
        labels = tuple(name for name, buttons in names.items() for _ in buttons)
        kind, name = typed(request, labels)
        if kind not in ("point", "circle"):
            return None
        selected = _key(name)
    matches = names.get(selected, set())
    return next(iter(matches)) if len(matches) == 1 else None


class ToolFinder:
    def __init__(self, root, header, normal, targets):
        self.root = root
        self.normal = normal
        self.targets = targets
        self.opened = False
        self.marked = self.timer = None
        self.opener = ttk.Button(normal, text="Find a tool…", command=self.open)
        self.opener.pack(side="right")
        self.form = ttk.Frame(header)
        row = ttk.Frame(self.form)
        row.pack(fill="x")
        ttk.Label(row, text="Tool name or request").pack(side="left", padx=(0, 6))
        self.query = tk.StringVar(root)
        self.entry = ttk.Entry(row, textvariable=self.query, width=23)
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Find", command=self.find).pack(side="left", padx=4)
        ttk.Button(row, text="Stop", command=self.close).pack(side="left")
        self.message = tk.StringVar(root)
        ttk.Label(self.form, textvariable=self.message, wraplength=520).pack(anchor="w")
        self.query.trace_add("write", self._edited)
        self.entry.bind("<Return>", self.find)
        self.entry.bind("<KP_Enter>", self.find)
        root.bind("<Control-f>", self.open, add="+")
        root.bind("<Control-F>", self.open, add="+")
        root.bind("<Escape>", self.close, add="+")
        root.bind("<FocusOut>", self._focus_out, add="+")
        root.bind("<Unmap>", self._unmapped, add="+")

    def open(self, *_):
        if not self.opened:
            self.previous_focus = self.root.focus_get()
            self.opened = True
            self.normal.pack_forget()
            self.form.pack(fill="x")
        self._clear()
        self.message.set("Enter a name or ask where a tool is.")
        self.entry.focus_set()
        self.entry.selection_range(0, "end")
        return "break"

    def close(self, *_):
        if self.opened:
            self._clear()
            self.opened = False
            self.query.set("")
            self.form.pack_forget()
            self.normal.pack(fill="x")
            focus = self.previous_focus
            if (focus is None or not focus.winfo_exists() or not focus.winfo_viewable()
                    or (isinstance(focus, ttk.Widget) and focus.instate(["disabled"]))):
                focus = self.opener
            focus.focus_set()
            return "break"
        return None

    def _clear(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.marked is not None and self.marked.master.winfo_exists():
            self.marked.master.configure(background=self.background)
        self.marked = None

    def _edited(self, *_):
        self._clear()
        self.message.set("")

    def _focus_out(self, _):
        if self.marked is not None:
            self.root.after_idle(self._check_focus)

    def _check_focus(self):
        if self.marked is not None:
            focus = self.root.focus_get()
            if not focus or focus.winfo_toplevel() != self.root:
                self._edited()

    def _unmapped(self, event):
        if self.marked is not None and event.widget in (self.root, self.marked, self.marked.master):
            self._edited()

    def _choices(self):
        for button, panel in self.targets:
            if button.winfo_exists() and button.winfo_viewable():
                text = str(button.cget("text"))
                yield button, (text, text.removesuffix("…"), panel)

    def find(self, *_):
        if not self.opened:
            return "break"
        self._clear()
        target = locate(self.query.get(), self._choices())
        if target is None:
            self.message.set("Name one tool or button shown in this launcher.")
        else:
            self.marked = target
            self.label = str(target.cget("text"))
            self.background = target.master.cget("background")
            self.disabled = target.instate(["disabled"])
            self.expires = monotonic() + DURATION
            target.master.configure(background=COLOR)
            status = " (currently unavailable)" if self.disabled else ""
            self.message.set(f'Highlighted “{target.cget("text")}”{status}.')
            self.timer = self.root.after(80, self._refresh)
        return "break"

    def _refresh(self):
        self.timer = None
        if self.marked is None:
            return
        if monotonic() >= self.expires:
            self._clear()
            self.message.set("Highlight cleared.")
        elif (locate(self.query.get(), self._choices()) != self.marked or
              str(self.marked.cget("text")) != self.label or
              self.marked.instate(["disabled"]) != self.disabled):
            self._clear()
            self.message.set("The launcher changed. Find the tool again.")
        else:
            self.timer = self.root.after(80, self._refresh)
