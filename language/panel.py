"""Review and approve local Glide plans in a desktop window."""

import argparse
import copy
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font

from local_session import LocalSession
from runtime_host import execute_plan, propose

PAPER = "#ecf2ed"
CARD = "#ffffff"
INK = "#17342e"
MUTED = "#4d645c"
LINE = "#c5d4ca"
GREEN = "#155b47"
RED = "#972f37"

GOAL_TITLES = {
    "archive": "Archive a document in Files",
    "pin": "Pin a note in Notes",
    "download": "Download a report from Browser",
}


def describe_action(action):
    verb = action["verb"]
    if verb in GOAL_TITLES:
        target = action["target"].title()
        return GOAL_TITLES[verb], [f"Target   {target}"]
    if verb == "heading":
        return "Create a document with Heading 1 (.docx)", [
            "Heading 1",
            action["title"],
            "Body",
            action["text"],
        ]
    if verb == "write":
        return "Create a Word document (.docx)", ["Exact document text", action["text"]]
    if verb == "pdf":
        return "Create a PDF with LibreOffice (.pdf)", [
            "Exact document text",
            action["text"],
        ]
    if verb in ("sheet", "chart"):
        title = (
            "Create a bar chart workbook (.xlsx)"
            if verb == "chart"
            else "Create an Excel workbook (.xlsx)"
        )
        return title, [f"{name}   →   {amount}" for name, amount in action["items"]]
    raise ValueError("Unsupported operation")


class Panel:
    voice = None

    def __init__(self, root, args):
        self.root, self.args = root, args
        self.input = tk.StringVar(root)
        self.status = tk.StringVar(root, value="Enter an instruction to get started.")
        self.heading = tk.StringVar(root, value="Proposed actions")
        self.actions = None
        self.planned_text = None
        self.job = None
        self.closing = False
        self.messages = queue.SimpleQueue()
        self.partial_text = queue.SimpleQueue()
        self.answer_button = None
        self.voice = None
        self.vocabulary_button = None
        self.revision = None
        self.listen = tk.BooleanVar(root, False)
        self.playback = tk.BooleanVar(root, False)
        self.provider_args = getattr(args, "provider_args", None)
        self.fallback_model = getattr(args, "fallback_model", None)
        self.speech_model = getattr(args, "speech_model", None)
        self.local_session = None
        self.provider_choice = None
        self.chooser_button = None
        self.provider_dialog = None
        self.draft_dialog = None
        self.floating = None
        self.preload = tk.BooleanVar(root, False)
        self.preload_button = None
        self.takeover_button = None
        self.codeword_button = None
        self.codeword = tk.BooleanVar(root, value=False)
        self.destination = tk.StringVar(root, value="Planner · Installed GGUF")

        root.title("Glide")
        root.geometry("760x650")
        root.minsize(590, 550)
        root.configure(bg=PAPER)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.stop())
        family = font.nametofont("TkDefaultFont").actual("family")
        self.body = (family, 11)
        self.label = (family, 11, "bold")

        content = tk.Frame(root, bg=PAPER)
        content.pack(fill="both", expand=True, padx=23, pady=16)
        header = tk.Frame(content, bg=PAPER)
        header.pack(fill="x")
        self.caption(header, "Glide", size=24, bold=True).pack(side="left")
        if getattr(args, "model", None) and not self.provider_args:
            self.chooser_button = self.link_button(header, "Planner settings", self.choose_provider)
        self.drafts_button = self.link_button(header, "Saved drafts", self.drafts)
        self.link_button(header, "Float controls", self.open_controls)

        if self.provider_args:
            destination = (
                f"Instruction text goes to {args.base_url}  ·  {args.provider_model}"
            )
            if self.fallback_model:
                destination += "\nLocal fallback enabled for connection failures."
            self.destination.set(destination)
        self.destination_label = self.caption(
            content,
            textvariable=self.destination,
            fg=RED if self.provider_args else MUTED,
            wraplength=510,
        )
        self.destination_label.pack(anchor="w", pady=(0, 12))
        if self.speech_model:
            from voice import VoiceSession

            self.voice = VoiceSession(
                self.speech_model,
                vocabulary=getattr(args, "vocabulary", "open"),
                spotter_model=getattr(args, "spotter_model", None),
            )
            consent = tk.Frame(content, bg=PAPER)
            consent.pack(fill="x", pady=(0, 6))
            for label, state in [
                ("Use microphone locally", self.listen),
                ("Speak status", self.playback),
            ]:
                if state is self.playback and getattr(args, "no_spoken_status", False):
                    continue
                tk.Checkbutton(
                    consent,
                    text=label,
                    variable=state,
                    bg=PAPER,
                    fg=INK,
                    borderwidth=0,
                    highlightthickness=0,
                    command=self.audio_consent,
                ).pack(side="left")
            if getattr(args, "vocabulary", "open") in ("catalog", "hybrid"):
                options = tk.Frame(content, bg=PAPER)
                self.voice_options = options
                self.voice_more = self.link_button(consent, "Voice options", self.toggle_options)
                self.hybrid = tk.BooleanVar(root, value=args.vocabulary == "hybrid")
                self.vocabulary_button = tk.Checkbutton(
                    consent,
                    text="Free dictation",
                    variable=self.hybrid,
                    bg=PAPER,
                    fg=INK,
                    command=self.change_vocabulary,
                )
                self.vocabulary_button.pack(side="left")
                self.vocabulary_button.configure(borderwidth=0,highlightthickness=0)
                self.hands_free = tk.BooleanVar(root, value=False)
                self.hands_button = tk.Checkbutton(
                    options,
                    text="Hands-free drafts",
                    variable=self.hands_free,
                    bg=PAPER,
                    fg=INK,
                    command=lambda: self.voice.set_hands_free(self.hands_free.get()),
                )
                self.hands_button.pack(side="left")
                self.sensitive_stop = tk.BooleanVar(root, value=False)
                tk.Checkbutton(
                    options,
                    text="Stop on uncertain matches",
                    variable=self.sensitive_stop,
                    bg=PAPER,
                    fg=INK,
                    command=lambda: self.voice.set_sensitive_stop(
                        self.sensitive_stop.get()
                    ),
                ).pack(side="left")
                self.near_halt = tk.BooleanVar(root, value=False)
                tk.Checkbutton(
                    options,
                    text="Pause on similar speech",
                    variable=self.near_halt,
                    bg=PAPER,
                    fg=INK,
                    command=lambda: self.voice.set_near_match_halt(self.near_halt.get()),
                ).pack(side="left")
                self.clap_stop = tk.BooleanVar(root, value=False)
                tk.Checkbutton(
                    options,
                    text="Stop on two claps",
                    variable=self.clap_stop,
                    bg=PAPER,
                    fg=INK,
                    command=lambda: self.voice.set_clap_stop(self.clap_stop.get()),
                ).pack(side="left")
                for widget in options.winfo_children():
                    widget.pack_forget()
                    widget.configure(borderwidth=0, highlightthickness=0)
                if getattr(args, "spotter_model", None):
                    self.codeword_button = tk.Checkbutton(
                        options, text="Stop on “red panda” (experimental)",
                        variable=self.codeword, command=self.change_vocabulary,
                        bg=PAPER, fg=INK, borderwidth=0, highlightthickness=0,
                    )
                for i, widget in enumerate(options.winfo_children()):
                    widget.grid(row=i // 2, column=i % 2, sticky="w")
        options = tk.Frame(content, bg=PAPER)
        self.instruction_bar = options
        options.pack(fill="x", pady=(0, 7))
        self.caption(options, "Instruction", bold=True).pack(side="left")
        if sys.platform == "win32":
            self.takeover = tk.BooleanVar(root, False)
            self.takeover_button = tk.Checkbutton(
                options,
                text="Stop run on Windows input",
                variable=self.takeover,
                bg=PAPER, fg=INK, borderwidth=0, highlightthickness=0,
            )
            self.takeover_button.pack(side="right")
        if getattr(args, "model", None) and not getattr(args, "cold_planner", False):
            self.preload_button = tk.Checkbutton(
                options,
                text="Load model as I type",
                variable=self.preload,
                bg=PAPER,
                fg=INK,
                borderwidth=0,
                highlightthickness=0,
                command=self.prepare_model,
            )
            self.preload_button.pack(side="right", padx=8)
        self.entry = tk.Entry(
            content,
            textvariable=self.input,
            font=self.body,
            bg=CARD,
            fg=INK,
            relief="flat",
            borderwidth=8,
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=GREEN,
            insertbackground=GREEN,
            disabledbackground=PAPER,
        )
        self.entry.pack(fill="x", ipady=2)
        self.entry.bind("<Return>", lambda _: self.plan())
        self.entry.bind("<KeyRelease>", self.prepare_model)
        controls = tk.Frame(content, bg=PAPER)
        controls.pack(fill="x", pady=(12, 16))
        self.plan_button = self.button(controls, "Plan", self.plan, INK, "left")
        if self.preload_button is not None:
            self.answer_button = self.button(
                controls, "Ask locally", self.ask, INK, "left"
            )
        self.run_button = self.button(
            controls, "Run approved plan", self.run, GREEN, "left"
        )
        self.stop_button = self.button(
            controls, "Stop  ·  Esc", self.stop, RED, "right"
        )

        self.caption(content, textvariable=self.heading, bold=True).pack(
            anchor="w", pady=(0, 7)
        )
        feedback = self.caption(content, textvariable=self.status, fg=MUTED)
        feedback.pack(side="bottom", anchor="w", fill="x", pady=(10, 0))
        content.bind("<Configure>", lambda e: feedback.configure(wraplength=max(e.width-10,250)))
        panel = tk.Frame(
            content, bg=CARD, highlightthickness=1, highlightbackground=LINE
        )
        panel.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(panel)
        scroll.pack(side="right", fill="y")
        self.details = tk.Text(
            panel,
            relief="flat",
            bg=CARD,
            fg=INK,
            wrap="word",
            font=self.body,
            height=10,
            padx=17,
            pady=13,
            highlightthickness=0,
            yscrollcommand=scroll.set,
        )
        self.details.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.details.yview)
        self.details.tag_configure("title", font=self.label, spacing3=5)
        self.details.tag_configure("muted", foreground=MUTED)
        self.details.tag_configure("error", foreground=RED)

        self.show("Try an instruction", [
            ("Plan a workflow", "title"),
            ('Create a document titled "Review" containing "The team meets at noon."', ""),
            ("Make a bar chart of Pens 7 and Ink 2.", ""),
            ("", ""),
            ("Review every step before running. Stop cancels pending work.", "muted"),
        ])
        self.input.trace_add("write", self.edited)
        self.update_controls()
        self.entry.focus_set()
        root.after(25, self.poll)

    def caption(self, parent, text="", *, size=11, bold=False, fg=INK, **kwargs):
        return tk.Label(
            parent,
            text=text,
            font=(self.body[0], size, "bold" if bold else "normal"),
            bg=PAPER,
            fg=fg,
            anchor="w",
            justify="left",
            **kwargs,
        )

    def link_button(self, parent, text, command):
        control = tk.Button(parent, text=text, command=command, fg=GREEN,
                            bg=PAPER, relief="flat", activebackground=CARD,
                            borderwidth=0, highlightthickness=0, padx=8, pady=6)
        control.pack(side="right")
        return control

    def toggle_options(self):
        if self.voice_options.winfo_manager():
            self.voice_options.pack_forget()
            self.voice_more.configure(text="Voice options")
        else:
            self.voice_options.pack(fill="x", pady=(0, 6), before=self.instruction_bar)
            self.voice_more.configure(text="Hide options")

    def button(self, parent, text, command, color, side):
        button = tk.Button(
            parent,
            text=text,
            command=command,
            font=self.label,
            fg=CARD,
            bg=color,
            activeforeground=CARD,
            activebackground=color,
            disabledforeground="#b9ccc2",
            relief="flat",
            padx=10,
            pady=7,
        )
        button.pack(side=side, padx=(0, 7) if side == "left" else 0)
        return button

    def show(self, heading, lines):
        self.heading.set(heading)
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        for text, tag in lines:
            self.details.insert("end", text + "\n", tag)
        self.details.configure(state="disabled")
        self.details.yview_moveto(0)

    def open_controls(self):
        if self.floating is not None and self.floating.winfo_exists():
            self.floating.lift()
            return
        self.floating = tk.Toplevel(self.root)
        bar = self.floating
        bar.title("Glide controls")
        bar.configure(bg=PAPER)
        bar.attributes("-topmost", True)
        bar.bind("<Escape>", lambda _: self.stop())
        bar.resizable(False, False)
        self.float_label = self.caption(bar, size=10, bold=True)
        self.float_label.pack(padx=12, pady=(6, 0))
        if sys.platform == "win32":
            from native.stop_choice import StopChoice

            self.key_choice = StopChoice(bar, self.status, self.hotkey_target)
            self.key_choice.pack(pady=4)
        self.float_stop = self.button(bar, "Stop", self.stop, RED, "right")
        self.button(bar, "Show Glide", self.show_panel, INK, "left")
        self.update_controls()

    def hotkey_target(self):
        job = self.job
        return job[1] if job is not None else None

    def show_panel(self):
        self.root.deiconify()
        self.root.lift()

    def prepare_model(self, event=None):
        if self.job or self.closing or self.provider_args or not self.preload_button:
            return
        if not self.preload.get():
            if event is None:
                self.retire_planner()
            return
        if len(self.input.get().strip()) < 3:
            return
        if self.local_session is None:
            self.local_session = LocalSession(self.args.planner_python, self.args.model)
        try:
            if self.local_session.prepare():
                self.status.set("Loading the model locally. Select Plan when ready.")
        except OSError:
            self.status.set("Could not preload. Select Plan to retry.")

    def drafts(self):
        if self.job is not None or self.closing:
            return
        if self.draft_dialog is not None and self.draft_dialog.winfo_exists():
            self.draft_dialog.lift()
            return
        from draft_dialog import DraftDialog

        def load(text):
            if self.job is None and not self.closing:
                self.input.set(text)

        self.draft_dialog = DraftDialog(self.root, self.input.get(), load)

    def choose_provider(self):
        if self.job is not None or self.closing or self.chooser_button is None:
            return
        if self.provider_dialog is not None and self.provider_dialog.winfo_exists():
            self.provider_dialog.lift()
            return
        from provider_chooser import ProviderChooser

        self.provider_dialog = ProviderChooser(
            self.root, self.provider_choice, self.set_provider
        )

    def set_provider(self, choice):
        if self.job is not None or self.closing or self.provider_choice == choice:
            return
        self.retire_planner()
        if choice is None:
            self.provider_args = self.fallback_model = None
            self.destination.set("Planner · Installed GGUF")
        else:
            url, alias, fallback = choice
            self.provider_args = [
                "--provider",
                "openai",
                f"--base-url={url}",
                f"--provider-model={alias}",
            ]
            self.fallback_model = self.args.model if fallback else None
            destination = f"Instruction text goes to {url}  ·  {alias}"
            if fallback:
                destination += "\nLocal GGUF fallback enabled for connection failures."
            self.destination.set(destination)
        self.provider_choice = choice
        self.destination_label.configure(fg=RED if choice else MUTED)
        self.edited()

    def update_controls(self):
        idle = self.job is None and not self.closing
        if self.takeover_button:
            self.takeover_button.configure(state="normal" if idle else "disabled")
        if self.preload_button:
            self.preload_button.configure(
                state="normal" if idle and not self.provider_args else "disabled"
            )
        if self.floating is not None and self.floating.winfo_exists():
            active = self.job and not self.job[1].is_set()
            self.float_stop.configure(state="normal" if active else "disabled")
            state = "Review" if self.actions else "Idle"
            if self.job:
                state = (
                    {"plan": "Planning", "ask": "Answering", "run": "Running"}[
                        self.job[0]
                    ]
                    if active
                    else "Stopping"
                )
            self.float_label.configure(
                text=state + (" · Mic enabled" if self.listen.get() else " · Mic off")
            )
        self.drafts_button.configure(state="normal" if idle else "disabled")
        if self.vocabulary_button is not None:
            if self.codeword_button is not None:
                self.codeword_button.configure(
                    state="normal" if idle and not self.listen.get() else "disabled"
                )
            self.vocabulary_button.configure(
                state="normal" if idle and not self.listen.get() else "disabled"
            )
            self.hands_button.configure(
                state="normal" if idle and self.hybrid.get() else "disabled"
            )
        if self.chooser_button is not None:
            self.chooser_button.configure(state="normal" if idle else "disabled")
        self.entry.configure(state="normal" if idle else "disabled")
        self.plan_button.configure(
            state="normal" if idle and self.input.get().strip() else "disabled"
        )
        if self.answer_button is not None:
            self.answer_button.configure(
                state="normal"
                if idle and not self.provider_args and self.input.get().strip()
                else "disabled"
            )
        self.run_button.configure(
            state="normal" if idle and self.actions else "disabled"
        )
        self.stop_button.configure(
            state="normal" if self.job and not self.job[1].is_set() else "disabled"
        )

    def change_vocabulary(self):
        if self.listen.get() or self.job is not None or self.closing:
            return
        from voice import VoiceSession

        replacement = VoiceSession(
            self.speech_model,
            vocabulary="hybrid" if self.hybrid.get() else "catalog",
            spotter_model=getattr(self.args, "spotter_model", None),
            sensitive_stop=self.sensitive_stop.get(),
            near_match_halt=self.near_halt.get(),
            codeword_stop=self.codeword.get(),
        )
        if self.clap_stop.get():
            replacement.set_clap_stop(True)
        self.voice.close()
        self.voice = replacement
        self.hands_free.set(False)
        self.update_controls()
        self.status.set("Enable the microphone, then say “Glide plan …” to draft.")

    def audio_consent(self):
        if not self.listen.get():
            self.revision = None
        if not self.playback.get():
            self.voice.silence()
        if self.listen.get() and not getattr(self, "listening", False):
            try:
                self.voice.start(consent=True)
                self.listening = True
                self.status.set("Starting local speech recognition…")
            except (ValueError, RuntimeError, OSError) as error:
                self.listen.set(False)
                self.status.set(str(error))
        elif not self.listen.get() and getattr(self, "listening", False):
            self.voice.disable_input()
            self.listening = False
            self.status.set("Microphone off.")
        self.update_controls()

    def announce(self, status):
        if self.voice and self.playback.get() and not self.closing:
            self.voice.speak(status, consent=True)

    def poll_audio(self):
        while self.voice:
            try:
                event = self.voice.events.get_nowait()
            except queue.Empty:
                break
            if event.kind == "speech_error":
                self.playback.set(False)
                self.status.set("Spoken status unavailable. " + event.text[:90])
            elif self.listen.get():
                if event.kind == "ready":
                    self.status.set(
                        "Listening locally. Say “Glide plan …” to draft or “Glide stop” or “Glide cancel” while busy."
                    )
                elif event.kind == "error":
                    self.listen.set(False)
                    self.audio_consent()
                    self.status.set("Microphone off. " + event.text[:100])
                elif self.voice.is_current(event):
                    if event.kind == "dictation" and self.job is None:
                        self.input.set(event.text)
                        self.status.set("Check the draft, then select Plan.")
                    elif (
                        event.kind == "revision"
                        and self.job
                        and event.target is self.job[1]
                        and event.target.is_set()
                        and self.hands_free.get()
                    ):
                        self.revision = event
                        self.status.set("Stopping to revise the draft…")
                        self.update_controls()
                    elif (
                        event.kind == "stop"
                        and self.job
                        and event.target is self.job[1]
                    ):
                        self.stop()
                        if getattr(event, "clap_stop", False):
                            self.status.set("Two claps detected. Stopping…")
                        elif getattr(event, "codeword_stop", False):
                            self.status.set("Red panda recognized. Stopping…")
                        elif getattr(event, "near_match_halt", False):
                            self.status.set("Similar speech detected. Stopping as a precaution…")
                        elif event.precautionary:
                            self.status.set("Uncertain voice match. Stopping…")

    def edited(self, *_):
        self.actions = self.planned_text = None
        if self.job is None:
            self.show("Proposed actions", [("The plan will appear here.", "muted")])
            self.status.set("Use Plan to review this instruction.")
        elif self.job[0] in ("plan", "ask"):
            self.job[1].set()
        self.update_controls()

    def start(self, kind, operation):
        if self.draft_dialog is not None:
            if self.draft_dialog.winfo_exists():
                self.draft_dialog.destroy()
            self.draft_dialog = None
            # Release cycles involving Tk variables on their owning thread.
            import gc

            gc.collect()
        self.revision = None
        guarded = kind == "run" and self.takeover_button is not None and self.takeover.get()
        if guarded:
            from native.takeover import TakeoverStop

            stop = TakeoverStop()
        else:
            stop = threading.Event()
        self.job = kind, stop
        if self.voice:
            self.voice.arm(stop)
            self.voice.silence()
            if kind == "run":
                self.announce("approved")
        self.update_controls()

        def work():
            try:
                message = operation(stop), None
            except Exception as exc:  # noqa: BLE001 - report worker errors on the Tk thread
                message = None, str(exc).strip() or type(exc).__name__
            finally:
                if guarded:
                    stop.close()
            self.messages.put(message)

        threading.Thread(target=work, name=f"glide-{kind}").start()

    def retire_planner(self):
        if self.local_session is not None:
            self.local_session.close()
            self.local_session = None

    def ask(self):
        text = self.input.get()
        if (
            self.job
            or self.closing
            or self.provider_args
            or not self.answer_button
            or not text.strip()
        ):
            return
        self.actions = self.planned_text = None
        if self.local_session is None:
            self.local_session = LocalSession(self.args.planner_python, self.args.model)
        session = self.local_session
        self.status.set("Answering locally. This mode has no action controls.")
        self.show("Local answer", [("Thinking…", "muted")])
        self.start(
            "ask",
            lambda stop: session.request(
                text, stop, on_text=lambda answer: self.partial_text.put((stop, answer))
            ),
        )

    def plan(self):
        text = self.input.get()
        if self.job is not None or self.closing or not text.strip():
            return
        self.actions = self.planned_text = None
        self.status.set(
            "Requesting a plan…" if self.provider_args else "Planning locally…"
        )
        self.show("Proposed actions", [("Glide is reading your instruction.", "muted")])
        if not self.provider_args and not getattr(self.args, "cold_planner", False):
            if self.local_session is None:
                self.local_session = LocalSession(
                    self.args.planner_python, self.args.model
                )
            session = self.local_session
            self.start("plan", lambda stop: (text, session.request(text, stop)))
            return
        self.start(
            "plan",
            lambda stop: (
                text,
                propose(
                    text,
                    self.args.model,
                    self.args.planner_python,
                    stop,
                    provider_args=self.provider_args,
                    fallback_model=self.fallback_model,
                    omit_provider_key=self.provider_choice is not None,
                ),
            ),
        )

    def run(self):
        if self.job is not None or self.closing or not self.actions:
            return
        if self.planned_text != self.input.get():
            self.edited()
            return
        actions = self.actions
        self.actions = self.planned_text = None
        self.status.set("Running approved actions…")
        self.heading.set("Approved actions")
        self.start(
            "run",
            lambda stop: (
                actions,
                execute_plan(
                    copy.deepcopy(actions),
                    warm_ocr=self.args.warm_ocr,
                    edge=self.args.edge,
                    stop=stop,
                    output_dir=self.args.output_dir,
                ),
            ),
        )

    def stop(self):
        self.revision = None
        if self.job is not None:
            self.job[1].set()
            if self.voice:
                self.voice.silence()
            self.status.set("Stopping…")
            self.update_controls()

    def close(self):
        self.closing = True
        self.retire_planner()
        if self.voice:
            self.voice.close()
            self.voice = None
        if self.job is None:
            self.root.destroy()
        else:
            self.stop()

    def show_plan(self, text, plan):
        if plan["clarify"] or not plan["actions"]:
            self.show(
                "Clarification needed",
                [(plan["clarify"] or "No actions proposed.", "error")],
            )
            self.status.set("Edit the instruction and plan again.")
            return
        actions = copy.deepcopy(plan["actions"])
        lines = []
        for index, action in enumerate(actions, 1):
            title, parameters = describe_action(action)
            lines.append((f"{index}. {title}", "title"))
            lines.extend((parameter, "") for parameter in parameters)
            lines.append(("", ""))
        if any(action["verb"] in GOAL_TITLES for action in actions):
            lines.append(
                ("Files, Notes, and Browser run in temporary test desktops.", "muted")
            )
        if any(
            action["verb"] in ("write", "heading", "sheet", "pdf", "chart")
            for action in actions
        ):
            lines.append((f"Artifact base folder   {self.args.output_dir}", "muted"))
        self.show("Proposed actions", lines)
        self.actions, self.planned_text = actions, text
        self.status.set("Review each action. Select Run approved plan when ready.")

    def show_results(self, actions, results, stopped):
        lines = []
        for index, (action, result) in enumerate(zip(actions, results), 1):
            title, _ = describe_action(action)
            if action["verb"] in GOAL_TITLES:
                title = f"{title} · {action['target'].title()}"
            lines.append((f"{index}. {title}", "title"))
            errors = result["errors"]
            lines.extend((str(error), "error") for error in errors)
            if not errors and result.get("verified") is True:
                lines.append(("Verified", ""))
            elif not errors:
                lines.append(("Could not verify the result.", "error"))
            if result.get("artifact"):
                lines.append((f"Saved to   {result['artifact']}", ""))
            lines.append(("", ""))
        if len(results) < len(actions):
            pending = len(actions) - len(results)
            operation = "operation" if pending == 1 else "operations"
            lines.append((f"Skipped {pending} remaining {operation}.", "muted"))
        self.show("Run results", lines)
        failed = len(results) != len(actions) or any(
            result["errors"] or result.get("verified") is not True for result in results
        )
        if stopped:
            self.status.set("Stopped. Review the results for any completed operations.")
        elif failed:
            self.status.set("Run ended with unverified operations.")
        else:
            self.status.set("All approved operations verified.")

    def poll(self):
        self.poll_audio()
        if self.job and self.job[0] == "ask":
            latest = None
            while not self.partial_text.empty():
                target, chunk = self.partial_text.get_nowait()
                if target is self.job[1] and not target.is_set():
                    latest = chunk
            if latest:
                self.show("Local answer", [(latest, "")])
        try:
            result, error = self.messages.get_nowait()
        except queue.Empty:
            self.root.after(25, self.poll)
            return
        kind, stop = self.job
        revision = getattr(self, "revision", None)
        self.revision = None
        replacement = None
        if self.voice:
            if (
                revision is not None
                and revision.target is stop
                and self.listen.get()
                and self.voice.is_current(revision)
                and stop.is_set()
            ):
                replacement = revision.text
            self.voice.disarm()
        stopped = stop.is_set()
        self.job = None
        if self.closing:
            self.root.destroy()
            return
        if kind == "ask":
            while not self.partial_text.empty():
                self.partial_text.get_nowait()
            if stopped or error:
                self.show("Local answer", [("Stopped." if stopped else error, "error")])
                self.status.set("No action proposed.")
            else:
                self.show("Local answer", [(result, "")])
                self.status.set("Generated locally. Check the answer before using it.")
        elif stopped and kind == "plan":
            self.show("Proposed actions", [("Planning stopped.", "muted")])
            self.status.set("Use Plan to start again.")
        elif error is not None:
            self.show(
                "Planning error" if kind == "plan" else "Run error", [(error, "error")]
            )
            self.status.set("Stopped." if stopped else "Review the error above.")
        elif kind == "plan":
            self.show_plan(*result)
        else:
            self.show_results(*result, stopped)
        if getattr(stop, "reason", None) == "input":
            self.status.set("Windows input detected. Pending work stopped. Check results and plan again.")
        elif getattr(stop, "reason", None) == "unavailable":
            self.status.set("Could not check Windows input. Stopped. Check results before retrying.")
        if replacement:
            # Preserve the result of any already completed work for review.
            self.input.set(replacement)
            if kind == "run" and result is not None:
                self.show_results(*result, stopped=True)
            elif error:
                self.show("Interrupted", [(error, "error")])
            self.status.set("Stopped. Review the replacement draft, then choose Plan.")
        if stopped:
            self.announce("stopped")
        elif error or (kind == "plan" and not self.actions):
            self.announce("error")
        elif kind == "plan":
            self.announce("review")
        elif kind == "ask":
            self.announce("finished")
        else:
            ok = len(result[0]) == len(result[1]) and all(
                r["verified"] for r in result[1]
            )
            self.announce("finished" if ok else "error")
        self.update_controls()
        self.root.after(25, self.poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path)
    parser.add_argument(
        "--cold-planner",
        action="store_true",
        help="Unload local weights after every plan",
    )
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument("--no-spoken-status", action="store_true")
    parser.add_argument(
        "--vocabulary", choices=["open", "catalog", "hybrid"], default="open"
    )
    parser.add_argument("--base-url")
    parser.add_argument("--provider-model")
    parser.add_argument("--allow-hosted", action="store_true")
    parser.add_argument(
        "--fallback-model",
        type=Path,
        help="Use this local GGUF if the chat connection fails",
    )
    parser.add_argument("--warm-ocr", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.spotter_model and (not args.speech_model or args.vocabulary == "open"):
        parser.error(
            "Use --spotter-model with --speech-model and --vocabulary catalog or hybrid"
        )
    if args.base_url:
        if args.model or not args.provider_model:
            parser.error("Use --base-url with --provider-model and omit --model")
        from provider import OpenAIChatModel

        OpenAIChatModel(
            args.base_url, args.provider_model, allow_hosted=args.allow_hosted
        )
        args.provider_args = [
            "--provider",
            "openai",
            "--base-url",
            args.base_url,
            "--provider-model",
            args.provider_model,
        ]
        if args.allow_hosted:
            args.provider_args.append("--allow-hosted")
    elif (
        not args.model
        or args.allow_hosted
        or args.provider_model
        or args.fallback_model
    ):
        parser.error(
            "Use --model for local planning or set --base-url and --provider-model"
        )
    args.output_dir = args.output_dir.resolve()
    root = tk.Tk()
    Panel(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
