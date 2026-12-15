"""Interactive preview and one-use replay on disposable offline apps."""

import argparse
import io
import queue
import threading
import tkinter as tk
from contextlib import closing, nullcontext
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk
from playwright.sync_api import sync_playwright

from .preview import Task, trial
from .stream import Model
from .vision import Vision

SAMPLES = {
    "Desktop": ("Pin the Quartz note", "Unpin"),
    "Directory": (
        'Open the area for employees and add member "Rae" to Design',
        "Rae joined Design",
    ),
}


class Studio:
    def __init__(self, root, args):
        self.root, self.args = root, args
        root.title("Glide   /   Live lab")
        root.configure(bg="#eaf0ec")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.cancel())
        self.stop = self.preview = None
        self.closing = False
        self.messages = queue.SimpleQueue()
        self.app = tk.StringVar(value="Desktop")
        self.task = tk.StringVar()
        self.expected = tk.StringVar()
        self.status = tk.StringVar()
        content = tk.Frame(root, bg="#eaf0ec")
        content.pack(padx=20, pady=16, fill="both", expand=True)
        content.columnconfigure(1, weight=1)

        def label(text, row):
            tk.Label(
                content,
                text=text,
                bg="#eaf0ec",
                fg="#1c3e35",
                font=("TkDefaultFont", 10, "bold"),
            ).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=4)

        label("Offline app", 0)
        self.selector = ttk.Combobox(
            content,
            state="readonly",
            textvariable=self.app,
            values=list(SAMPLES),
            width=15,
        )
        self.selector.grid(row=0, column=1, sticky="w")
        self.selector.bind("<<ComboboxSelected>>", self.sample)
        self.entries = []
        for i, (text, var) in enumerate(
            [("Instruction", self.task), ("Expected text", self.expected)], 1
        ):
            label(text, i)
            control = ttk.Entry(content, textvariable=var, width=60)
            control.grid(row=i, column=1, sticky="ew", ipady=3)
            self.entries.append(control)
            var.trace_add("write", self.edit)
        self.frame = tk.Canvas(
            content, width=600, height=400, bg="#173c34", highlightthickness=0
        )
        self.frame.grid(row=3, column=0, columnspan=2, pady=12)
        self.frame.create_text(
            300,
            190,
            text="Preview actions on a disposable copy",
            fill="white",
            font=("TkDefaultFont", 15),
        )
        self.frame.create_text(
            300,
            222,
            text="The replay runs on a fresh copy. Neither copy keeps your changes.",
            fill="#b9daca",
        )
        controls = tk.Frame(content, bg="#eaf0ec")
        controls.grid(row=4, column=0, columnspan=2, sticky="ew")
        self.plan = ttk.Button(
            controls, text="Preview", command=lambda: self.start(False)
        )
        self.run = ttk.Button(
            controls, text="Approve and replay once", command=lambda: self.start(True)
        )
        self.cancel_button = ttk.Button(
            controls, text="Stop  ·  Esc", command=self.cancel
        )
        for button in (self.plan, self.run, self.cancel_button):
            button.pack(
                side="right" if button is self.cancel_button else "left", padx=4
            )
        tk.Label(
            content,
            textvariable=self.status,
            anchor="w",
            justify="left",
            wraplength=590,
            bg="#eaf0ec",
            fg="#173c34",
            height=3,
        ).grid(row=5, column=0, columnspan=2, sticky="ew")
        self.sample()
        root.after(25, self.poll)

    def sample(self, *_):
        task, expected = SAMPLES[self.app.get()]
        self.task.set(task)
        self.expected.set(expected)

    def edit(self, *_):
        self.preview = None
        self.status.set("Choose Preview. Check every proposed action before replay.")
        self.refresh()

    def refresh(self):
        busy = self.stop is not None
        self.selector.configure(state="disabled" if busy else "readonly")
        for entry in self.entries:
            entry.configure(state="disabled" if busy else "normal")
        self.plan.configure(state="disabled" if busy else "normal")
        self.run.configure(state="normal" if self.preview and not busy else "disabled")
        self.cancel_button.configure(state="normal" if busy else "disabled")

    def cancel(self):
        if self.stop is not None:
            self.stop.set()
            self.status.set("Stopping…")

    def close(self):
        self.closing = True
        if self.stop is None:
            self.root.destroy()
        else:
            self.cancel()

    def start(self, replay):
        if self.stop is not None or (replay and self.preview is None):
            return
        try:
            task = Task(self.app.get(), self.task.get(), self.expected.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return
        prior = self.preview if replay else None
        self.preview = None
        self.stop = stop = threading.Event()
        self.refresh()
        self.status.set(
            "Rechecking approved steps…" if replay else "Exploring the offline copy…"
        )

        def work():
            args = self.args
            try:
                with (
                    sync_playwright() as pw,
                    nullcontext(None)
                    if replay
                    else closing(Model(args.planner_python, args.model)) as model,
                    closing(Vision(args.tessdata)) as vision,
                    closing(
                        pw.chromium.launch(
                            channel="msedge" if args.edge else None,
                            args=["--disable-gpu"],
                        )
                    ) as browser,
                ):
                    preview, report = trial(
                        browser,
                        model,
                        task,
                        stop,
                        vision,
                        lambda png: self.messages.put(("frame", png)),
                        approved=prior,
                    )
                self.messages.put(("done", (preview, report, replay)))
            except Exception as exc:  # noqa: BLE001 - convey worker errors to Tk
                self.messages.put(("error", str(exc) or type(exc).__name__))

        threading.Thread(target=work).start()

    def poll(self):
        while not self.messages.empty():
            kind, data = self.messages.get()
            if kind == "frame":
                with Image.open(io.BytesIO(data)) as source:
                    self.photo = ImageTk.PhotoImage(
                        source.resize((600, 400), Image.Resampling.LANCZOS)
                    )
                self.frame.delete("all")
                self.frame.create_image(0, 0, image=self.photo, anchor="nw")
                continue
            stopped = self.stop.is_set()
            self.stop = None
            if self.closing:
                self.root.destroy()
                return
            if stopped or kind == "error":
                self.status.set("Stopped." if stopped else data)
            else:
                preview, report, replay = data
                if not replay:
                    self.preview = preview
                self.status.set(
                    (
                        f"Replay matched in {report['elapsed_ms']} ms. "
                        if replay
                        else "Preview only. "
                    )
                    + " → ".join(report["actions"])
                )
            self.refresh()
        self.root.after(25, self.poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("model", "planner-python", "tessdata"):
        parser.add_argument("--" + name, type=Path, required=True)
    root = tk.Tk()
    Studio(root, parser.parse_args())
    root.mainloop()


if __name__ == "__main__":
    main()
