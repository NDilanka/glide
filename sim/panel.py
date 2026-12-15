"""Interactive local Glide demo. The host can only open the bundled desktop."""

import argparse
import io
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageTk
from playwright.sync_api import sync_playwright
from trials import controller, trial

CHOICES = {
    "files": "Archive Atlas",
    "notes": "Pin Coral",
    "browser": "Save Lemon",
}
INK, PAPER, TEAL = "#153837", "#f0f5f2", "#10675e"


class Viewer:
    """Single-use run. A stop latch is never cleared or shared with a new run."""

    def __init__(self, delay=0.72):
        self.stop = threading.Event()
        self.events = queue.SimpleQueue()
        self.delay = delay

    def show(self, page, word, step):
        point = None
        message = f"Looking for {word}…"
        if step is not None:
            message = f"{word} · {step['outcome']}"
            if step["outcome"] in ("preview", "delivered"):
                point = step["calls"][-1]["point"]
        self.events.put(("frame", page.screenshot(timeout=3000), point, message))

    def run(self, task, execute, tessdata, edge):
        args = SimpleNamespace(vlm=None, warm_ocr=tessdata, execute=execute)
        try:
            with sync_playwright() as pw, controller(args) as worker:
                browser = pw.chromium.launch(
                    channel="msedge" if edge else None,
                    headless=True,
                    args=["--disable-gpu"],
                )
                try:
                    row = trial(browser, worker, args, task, 0, "paced", viewer=self)
                finally:
                    browser.close()
            self.events.put(("result", row))
        except Exception as exc:  # noqa: BLE001 - always return the UI to an idle state
            self.events.put(
                ("error", str(exc).splitlines()[0] if str(exc) else type(exc).__name__)
            )


class Panel:
    def __init__(self, root, tessdata, edge):
        self.root, self.tessdata, self.edge = root, tessdata, edge
        self.viewer = None
        self.closing = False
        self.task = tk.StringVar(root, value="files")
        self.status = tk.StringVar(
            root,
            value="Preview checks the first target. Run starts from a fresh desktop.",
        )
        root.title("Glide  /  Desktop lab")
        root.configure(bg=PAPER)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.stop())
        root.resizable(False, False)
        ratio = min(
            1.0,
            (root.winfo_screenheight() - 245) / 600,
            (root.winfo_screenwidth() - 60) / 900,
        )
        self.size = (int(900 * ratio), int(600 * ratio))
        header = tk.Frame(root, bg=PAPER)
        header.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(
            header,
            text="GLIDE   /   Desktop lab",
            font=("Arial", 15, "bold"),
            fg=INK,
            bg=PAPER,
        ).pack(side="left")
        tk.Label(
            header,
            text="OFFLINE   •   CPU   •   TEST APPS ONLY",
            font=("Arial", 9, "bold"),
            fg=TEAL,
            bg=PAPER,
        ).pack(side="right")
        self.canvas = tk.Canvas(
            root, width=self.size[0], height=self.size[1], bg=INK, highlightthickness=0
        )
        self.canvas.pack(padx=16)
        self.canvas.create_text(
            self.size[0] / 2,
            self.size[1] / 2,
            text="Choose a task to open its temporary desktop.",
            fill="white",
            font=("Arial", 14),
        )
        tk.Label(
            root,
            textvariable=self.status,
            bg=PAPER,
            fg=INK,
            anchor="w",
            font=("Arial", 11),
            wraplength=self.size[0] - 8,
        ).pack(fill="x", padx=16, pady=(8, 6))
        choices = tk.Frame(root, bg=PAPER)
        choices.pack(fill="x", padx=16)
        self.inputs = []
        for key, label in CHOICES.items():
            button = tk.Radiobutton(
                choices,
                text=label,
                variable=self.task,
                value=key,
                bg=PAPER,
                fg=INK,
                activebackground=PAPER,
                selectcolor="white",
                font=("Arial", 11),
            )
            button.pack(side="left", padx=(0, 8))
            self.inputs.append(button)
        actions = tk.Frame(root, bg=PAPER)
        actions.pack(fill="x", padx=16, pady=(8, 14))

        def action(label, fn, color, side):
            button = tk.Button(
                actions,
                text=label,
                command=fn,
                fg="white",
                bg=color,
                activebackground=color,
                activeforeground="white",
                relief="flat",
                padx=16,
                pady=7,
                font=("Arial", 11, "bold"),
            )
            button.pack(side=side, padx=(0, 6))
            return button

        self.inputs.append(action("Preview", lambda: self.start(False), INK, "left"))
        self.inputs.append(action("Run task", lambda: self.start(True), TEAL, "left"))
        self.cancel = action("Stop  ·  Esc", self.stop, "#a12f32", "right")
        self.cancel.configure(state="disabled")
        root.after(25, self.poll)

    def start(self, execute):
        if self.viewer is not None or self.closing:
            return
        self.viewer = Viewer()
        self.execute = execute
        for button in self.inputs:
            button.configure(state="disabled")
        self.cancel.configure(state="normal")
        self.status.set("Starting a fresh offline desktop…")
        self.canvas.delete("all")
        threading.Thread(
            target=self.viewer.run,
            args=(self.task.get(), execute, self.tessdata, self.edge),
        ).start()

    def stop(self):
        if self.viewer is not None:
            self.viewer.stop.set()
            self.status.set("Stopped. Closing the temporary desktop…")
            self.cancel.configure(state="disabled")

    def close(self):
        self.closing = True
        if self.viewer is None:
            self.root.destroy()
        else:
            self.stop()

    def poll(self):
        while self.viewer is not None:
            try:
                event = self.viewer.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "frame":
                if self.viewer.stop.is_set():
                    continue
                _, png, point, message = event
                with Image.open(io.BytesIO(png)) as im:
                    self.photo = ImageTk.PhotoImage(
                        im.resize(self.size, Image.Resampling.LANCZOS)
                    )
                self.canvas.delete("all")
                self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
                if point:
                    x, y = point[0] * self.size[0] / 900, point[1] * self.size[1] / 600
                    self.canvas.create_oval(
                        x - 13, y - 13, x + 13, y + 13, outline="#fd6338", width=4
                    )
                self.status.set(message)
                continue
            if self.viewer.stop.is_set():
                self.status.set(
                    "Stopped. Previously submitted clicks may have landed. A new run starts fresh."
                )
            elif event[0] == "error":
                self.status.set("Could not run  ·  " + event[1][:110])
            elif event[1]["errors"]:
                self.status.set("Could not verify  ·  " + ", ".join(event[1]["errors"]))
            elif self.execute:
                self.status.set(
                    CHOICES[self.task.get()]
                    + " verified. The temporary desktop has been discarded."
                )
            else:
                self.status.set(
                    "Preview only. The ring marks the first proposed click. No input was sent."
                )
            self.viewer = None
            self.cancel.configure(state="disabled")
            for button in self.inputs:
                button.configure(state="normal")
        if self.closing and self.viewer is None:
            self.root.destroy()
        else:
            self.root.after(25, self.poll)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warm-ocr", required=True, type=Path)
    parser.add_argument("--edge", action="store_true", default=sys.platform == "win32")
    args = parser.parse_args()
    window = tk.Tk()
    Panel(window, args.warm_ocr, args.edge)
    window.mainloop()
