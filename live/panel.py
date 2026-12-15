"""Interactive preview and one-use replay on disposable offline apps."""

import argparse
import io
import queue
import sys
import threading
import tkinter as tk
from contextlib import closing, nullcontext
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk
from playwright.sync_api import sync_playwright

from .annotations import ReviewAnnotations
from .preview import Task, trial
from .stream import Model
from .vision import Vision

SAMPLES = {
    "Desktop": ("Pin the Quartz note", "Unpin"),
    "Directory": (
        'Open the area for employees and add member "Rae" to Design',
        "Rae joined Design",
    ),
    "Long Directory": ("Open dossier Juniper", "Juniper dossier opened"),
}
DISPLAY_SIZE = (600, 400)


class Studio:
    def __init__(self, root, args):
        self.root, self.args = root, args
        root.title("Glide   /   Live lab")
        root.configure(bg="#eaf0ec")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.cancel())
        self.stop = self.preview = None
        self.review_index = 0
        self.manual_stop = False
        self.closing = False
        self.messages = queue.SimpleQueue()
        self.voice = self.reader = self.read_request = None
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
            content,
            width=DISPLAY_SIZE[0],
            height=DISPLAY_SIZE[1],
            bg="#173c34",
            highlightthickness=0,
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
        self.annotations = ReviewAnnotations(content, self.frame, DISPLAY_SIZE)
        self.review_controls = tk.Frame(content, bg="#eaf0ec")
        self.review_controls.grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(0, 8)
        )
        self.review_prev = ttk.Button(
            self.review_controls, text="Previous", command=lambda: self.review_step(-1)
        )
        self.review_prev.pack(side="left", padx=4)
        self.review_next = ttk.Button(
            self.review_controls, text="Next", command=lambda: self.review_step(1)
        )
        self.review_next.pack(side="right", padx=4)
        self.review_label = ttk.Label(
            self.review_controls, anchor="center", justify="center", wraplength=390
        )
        self.review_label.pack(fill="x", expand=True)
        self.review_controls.grid_remove()
        controls = tk.Frame(content, bg="#eaf0ec")
        controls.grid(row=5, column=0, columnspan=2, sticky="ew")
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
        if sys.platform == "win32":
            from native.stop_choice import StopChoice

            self.key_choice = StopChoice(controls, self.status, self.hotkey_target)
            self.key_choice.pack(side="right")
        tk.Label(
            content,
            textvariable=self.status,
            anchor="w",
            justify="left",
            wraplength=590,
            bg="#eaf0ec",
            fg="#173c34",
            height=3,
        ).grid(row=6, column=0, columnspan=2, sticky="ew")
        if speech_model := getattr(args, "speech_model", None):
            from voice import VoiceSession

            self.voice = VoiceSession(
                speech_model,
                vocabulary="catalog",
                echo_suppression=False,
                spotter_model=getattr(args, "spotter_model", None),
            )
            self.listen = tk.BooleanVar(root, value=False)
            self.voice_status = tk.StringVar(root, value="Microphone off")
            voice_controls = tk.Frame(content, bg="#eaf0ec")
            voice_controls.grid(row=7, column=0, columnspan=2, sticky="ew")
            self.mic = ttk.Checkbutton(
                voice_controls,
                text="Enable voice Stop",
                variable=self.listen,
                command=self.audio_consent,
            )
            self.mic.pack(side="left", padx=4)
            self.sensitive_stop = tk.BooleanVar(root, value=False)
            ttk.Checkbutton(
                voice_controls,
                text="Stop on uncertain matches",
                variable=self.sensitive_stop,
                command=lambda: self.voice.set_sensitive_stop(
                    self.sensitive_stop.get()
                ),
            ).pack(side="left", padx=4)
            self.clap_stop = tk.BooleanVar(root, value=False)
            ttk.Checkbutton(
                voice_controls,
                text="Stop on two claps",
                variable=self.clap_stop,
                command=lambda: self.voice.set_clap_stop(self.clap_stop.get()),
            ).pack(side="left", padx=4)
            tk.Label(
                voice_controls,
                textvariable=self.voice_status,
                bg="#eaf0ec",
                fg="#173c34",
                anchor="w",
                justify="left",
                wraplength=420,
            ).pack(side="left", fill="x", expand=True, padx=8)
        if getattr(args, "vlm_python", None) and getattr(args, "model_dir", None):
            from .review_reader import ReviewReader

            self.reader = ReviewReader(args.vlm_python, args.model_dir, self.messages)
            self.read_controls = ttk.Frame(content)
            self.read_controls.grid(
                row=8, column=0, columnspan=2, sticky="ew", pady=(6, 0)
            )
            self.read_button = ttk.Button(
                self.read_controls,
                text="Read highlighted word locally",
                command=self.read_word,
            )
            self.read_button.pack(side="left", padx=4)
            self.read_status = tk.StringVar(root)
            ttk.Label(
                self.read_controls, textvariable=self.read_status, wraplength=370
            ).pack(side="left", padx=6)
            self.read_controls.grid_remove()
        self.sample()
        root.after(25, self.poll)

    def sample(self, *_):
        task, expected = SAMPLES[self.app.get()]
        self.task.set(task)
        self.expected.set(expected)

    def edit(self, *_):
        self.clear_review()
        self.preview = None
        self.status.set("Choose Preview. Check every proposed action before replay.")
        self.refresh()

    def clear_review(self):
        self.annotations.reset()
        self.clear_read(release=False)
        self.review_index = 0
        self.review_controls.grid_remove()
        self.frame.delete("review-target")
        return self.reader.release() if self.reader is not None else None

    def show_frame(self, png, box=None):
        with Image.open(io.BytesIO(png)) as source:
            width, height = source.size
            self.photo = ImageTk.PhotoImage(
                source.resize(DISPLAY_SIZE, Image.Resampling.LANCZOS)
            )
        self.frame.delete("all")
        self.frame.create_image(0, 0, image=self.photo, anchor="nw")
        if box is not None:
            x, y, w, h = box
            scale_x, scale_y = DISPLAY_SIZE[0] / width, DISPLAY_SIZE[1] / height
            rect = (
                max(0, x) * scale_x,
                max(0, y) * scale_y,
                min(width, x + w) * scale_x,
                min(height, y + h) * scale_y,
            )
            for color, stroke in (("#173c34", 5), ("#ffd167", 3)):
                self.frame.create_rectangle(
                    *rect, outline=color, width=stroke, tags=("review-target",)
                )
            return rect
        return None

    def review_step(self, offset):
        preview = self.preview
        if preview is None or not preview.review:
            return
        self.clear_read()
        total = len(preview.review)
        index = self.review_index = min(total, max(0, self.review_index + offset))
        self.review_prev.configure(state="normal" if index else "disabled")
        self.review_next.configure(state="normal" if index < total else "disabled")
        if index == total:
            self.annotations.hide()
            self.review_label.configure(text="Preview result")
            self.show_frame(preview.result_png)
        else:
            self.review_label.configure(
                text=f"Step {index + 1} of {total} · {preview.steps[index][0]}"
            )
            step = preview.review[index]
            rect = self.show_frame(step.png, step.box)
            self.annotations.show(preview, index, rect)
            if self.reader is not None and step.text_label and step.box:
                self.read_controls.grid()
                self.read_button.state(["!disabled"])
        self.review_controls.grid()

    def clear_read(self, *, release=True):
        if self.reader is None:
            return
        if self.read_request is not None:
            self.read_request[0].set()
            self.read_request = None
            if release:
                self.reader.release()
            if self.voice is not None:
                self.voice.disarm()
        self.read_status.set("")
        self.read_controls.grid_remove()
        self.refresh()

    def read_word(self):
        if (
            self.closing
            or self.reader is None
            or self.read_request
            or self.stop
            or not self.preview
        ):
            return
        if self.review_index >= len(self.preview.review):
            return
        step = self.preview.review[self.review_index]
        if not step.text_label or not step.box:
            return
        stop = threading.Event()
        self.read_request = (stop, self.preview, self.review_index, step)
        if self.voice is not None and self.listen.get():
            self.voice.arm(stop)
        self.read_status.set("Reading the highlighted crop…")
        self.read_button.state(["disabled"])
        self.reader.read(stop, step)
        self.refresh()

    def finish_read(self, stop, answer, error):
        if self.read_request is None or stop is not self.read_request[0]:
            return
        _, preview, index, step = self.read_request
        self.read_request = None
        if self.voice is not None:
            self.voice.disarm()
        if (
            self.closing
            or self.preview is not preview
            or self.review_index != index
            or preview.review[index] is not step
        ):
            return
        label = step.text_label
        if stop.is_set():
            self.reader.release()
            self.read_status.set("Visual read stopped.")
        elif error is not None:
            self.read_status.set(f"Could not read the crop. {error[:120]}")
        elif answer.casefold() == label.casefold():
            self.read_status.set(f"AI read “{answer}”. Matches “{label}”.")
        else:
            word = "".join(c for c in answer if c.isprintable())[:64]
            self.read_status.set(f"AI read “{word}”. Expected “{label}”.")
        self.read_button.state(["!disabled"])
        self.refresh()

    def refresh(self):
        busy = self.stop is not None
        self.selector.configure(state="disabled" if busy else "readonly")
        for entry in self.entries:
            entry.configure(state="disabled" if busy else "normal")
        self.plan.configure(state="disabled" if busy else "normal")
        self.run.configure(state="normal" if self.preview and not busy else "disabled")
        self.cancel_button.configure(
            state="normal" if busy or self.read_request else "disabled"
        )

    def audio_consent(self):
        if not self.listen.get():
            self.disable_voice()
            return
        self.voice.arm(
            self.stop or (self.read_request[0] if self.read_request else None)
        )
        try:
            self.voice.start(consent=True)
        except RuntimeError as exc:
            self.disable_voice(str(exc))
        else:
            self.voice_status.set("Starting local microphone…")

    def disable_voice(self, error=""):
        self.voice.disable_input()
        self.voice.disarm()
        self.listen.set(False)
        self.voice_status.set(
            f"Microphone off. {error[:120]}" if error else "Microphone off"
        )
        # Disabling input invalidates pending commands and blocks new capture events.
        while not self.voice.events.empty():
            self.voice.events.get_nowait()

    def poll_voice(self):
        while self.voice is not None and self.listen.get():
            try:
                event = self.voice.events.get_nowait()
            except queue.Empty:
                break
            if event.kind == "ready":
                self.voice_status.set(
                    "Listening locally · Say “Glide stop” or “Glide cancel”"
                )
            elif event.kind == "error":
                self.disable_voice(event.text)
            elif (
                event.kind == "stop"
                and event.target is not None
                and event.target
                is (self.stop or (self.read_request[0] if self.read_request else None))
                and self.voice.is_current(event)
            ):
                if getattr(event, "clap_stop", False):
                    self.voice_status.set("Two claps detected · Work stopped")
                elif event.precautionary:
                    self.voice_status.set("Uncertain voice match · Work stopped")
                if self.read_request:
                    self.read_status.set("Voice Stop heard. Stopping…")
                else:
                    self.status.set("Voice Stop heard. Stopping…")

    def hotkey_target(self):
        stop, read = self.stop, self.read_request
        if stop is not None:
            self.manual_stop = True
            return stop
        return read[0] if read else None

    def cancel(self):
        if self.read_request and not self.read_request[0].is_set():
            self.read_request[0].set()
            self.read_status.set("Stopping visual read…")
            self.reader.release()
        if self.stop is not None and not self.stop.is_set():
            self.manual_stop = True
            self.stop.set()
            self.status.set("Stopping…")

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.cancel()
        if self.reader is not None:
            self.reader.close()
        if self.voice is not None:
            self.voice.close()
            self.listen.set(False)
            self.voice_status.set("Microphone off")
            self.mic.state(["disabled"])
        if self.stop is None and (self.reader is None or self.reader.closed.is_set()):
            self.root.destroy()

    def start(self, replay):
        if self.closing or self.stop is not None or (replay and self.preview is None):
            return
        try:
            task = Task(self.app.get(), self.task.get(), self.expected.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return
        prior = self.preview if replay else None
        released = self.clear_review()
        self.preview = None
        self.manual_stop = False
        self.stop = stop = threading.Event()
        if self.voice is not None and self.listen.get():
            self.voice.arm(stop)
        self.refresh()
        self.status.set(
            "Rechecking approved steps…" if replay else "Exploring the offline copy…"
        )

        def work():
            args = self.args
            try:
                if released is not None and not released.wait(timeout=10):
                    raise TimeoutError(
                        "The visual reader did not close in time. Try the preview again."
                    )
                if stop.is_set():
                    raise InterruptedError("Stopped")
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
        self.poll_voice()
        latest_frame = None
        while not self.messages.empty():
            kind, data = self.messages.get()
            if kind == "read":
                self.finish_read(*data)
                continue
            if kind == "frame":
                latest_frame = data
                continue
            # Disarm under the voice session's lock before deciding the outcome.
            if self.voice is not None:
                self.voice.disarm()
            stopped = self.stop.is_set()
            self.stop = None
            if self.closing:
                continue
            if stopped:
                self.status.set("Stopped." if self.manual_stop else "Stopped by voice.")
            elif kind == "error":
                self.status.set(data)
            else:
                preview, report, replay = data
                if replay:
                    self.status.set(
                        f"Replay matched in {report['elapsed_ms']} ms. "
                        + " → ".join(report["actions"])
                    )
                else:
                    self.preview = preview
                    self.review_step(0)
                    latest_frame = None
                    self.status.set(
                        "Preview ready. Review each step before approving replay."
                    )
            self.refresh()
        if (
            self.closing
            and self.stop is None
            and (self.reader is None or self.reader.closed.is_set())
        ):
            self.root.destroy()
            return
        if latest_frame is not None:
            self.show_frame(latest_frame)
        self.root.after(25, self.poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument(
        "--speech-model", type=Path, help="Offer voice Stop with a local Vosk model"
    )
    for name in ("model", "planner-python", "tessdata"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--vlm-python", type=Path)
    parser.add_argument("--model-dir", type=Path)
    args = parser.parse_args()
    if bool(args.vlm_python) != bool(args.model_dir):
        parser.error("--vlm-python and --model-dir must be supplied together")
    root = tk.Tk()
    Studio(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
