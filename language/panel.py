"""Review and approve local Glide plans in a desktop window."""

import argparse
import copy
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font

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
    if verb == "write":
        return "Create a Word document (.docx)", ["Exact document text", action["text"]]
    if verb == "sheet":
        return "Create an Excel workbook (.xlsx)", [
            f"{name}   →   {amount}" for name, amount in action["items"]
        ]
    raise ValueError("Unsupported operation")


class Panel:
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

        root.title("Glide")
        root.geometry("760x650")
        root.minsize(540, 520)
        root.configure(bg=PAPER)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.stop())
        family = font.nametofont("TkDefaultFont").actual("family")
        self.body = (family, 11)
        self.label = (family, 11, "bold")

        content = tk.Frame(root, bg=PAPER)
        content.pack(fill="both", expand=True, padx=28, pady=22)
        self.caption(content, "Glide", size=29, bold=True).pack(anchor="w")
        self.caption(
            content,
            "Plan desktop tasks and review each action before running it.",
            fg=MUTED,
        ).pack(anchor="w", pady=(0, 21))

        self.caption(content, "Instruction", bold=True).pack(anchor="w", pady=(0, 7))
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
        self.caption(
            content,
            "Try “Archive Atlas” or “Make a sheet with rent 800.”",
            fg=MUTED,
            wraplength=450,
        ).pack(anchor="w", pady=(7, 14))

        controls = tk.Frame(content, bg=PAPER)
        controls.pack(fill="x", pady=(0, 20))
        self.plan_button = self.button(controls, "Plan", self.plan, INK, "left")
        self.run_button = self.button(
            controls, "Run approved plan", self.run, GREEN, "left"
        )
        self.stop_button = self.button(
            controls, "Stop  ·  Esc", self.stop, RED, "right"
        )

        self.caption(content, textvariable=self.heading, bold=True).pack(
            anchor="w", pady=(0, 7)
        )
        self.caption(content, textvariable=self.status, fg=MUTED).pack(
            side="bottom", anchor="w", fill="x", pady=(13, 0)
        )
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

        self.show("Proposed actions", [("The plan will appear here.", "muted")])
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
            padx=13,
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

    def update_controls(self):
        idle = self.job is None and not self.closing
        self.entry.configure(state="normal" if idle else "disabled")
        self.plan_button.configure(
            state="normal" if idle and self.input.get().strip() else "disabled"
        )
        self.run_button.configure(
            state="normal" if idle and self.actions else "disabled"
        )
        self.stop_button.configure(
            state="normal" if self.job and not self.job[1].is_set() else "disabled"
        )

    def edited(self, *_):
        self.actions = self.planned_text = None
        if self.job is None:
            self.show("Proposed actions", [("The plan will appear here.", "muted")])
            self.status.set("Use Plan to review this instruction.")
        self.update_controls()

    def start(self, kind, operation):
        stop = threading.Event()
        self.job = kind, stop
        self.update_controls()

        def work():
            try:
                self.messages.put((operation(stop), None))
            except Exception as exc:  # noqa: BLE001 - report worker errors on the Tk thread
                self.messages.put((None, str(exc).strip() or type(exc).__name__))

        threading.Thread(target=work, name=f"glide-{kind}").start()

    def plan(self):
        text = self.input.get()
        if self.job is not None or self.closing or not text.strip():
            return
        self.actions = self.planned_text = None
        self.status.set("Planning locally…")
        self.show("Proposed actions", [("Glide is reading your instruction.", "muted")])
        self.start(
            "plan",
            lambda stop: (
                text,
                propose(text, self.args.model, self.args.planner_python, stop),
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
        if self.job is not None:
            self.job[1].set()
            self.status.set("Stopping…")
            self.update_controls()

    def close(self):
        self.closing = True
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
        if any(action["verb"] in ("write", "sheet") for action in actions):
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
            if not errors:
                lines.append(("Verified", ""))
            if result.get("artifact"):
                lines.append((f"Saved to   {result['artifact']}", ""))
            lines.append(("", ""))
        if len(results) < len(actions):
            pending = len(actions) - len(results)
            operation = "operation" if pending == 1 else "operations"
            lines.append((f"Skipped {pending} remaining {operation}.", "muted"))
        self.show("Run results", lines)
        failed = len(results) != len(actions) or any(
            result["errors"] for result in results
        )
        if stopped:
            self.status.set("Stopped. Review the results for any completed operations.")
        elif failed:
            self.status.set("Run ended with unverified operations.")
        else:
            self.status.set("All approved operations verified.")

    def poll(self):
        try:
            result, error = self.messages.get_nowait()
        except queue.Empty:
            self.root.after(25, self.poll)
            return
        kind, stop = self.job
        stopped = stop.is_set()
        self.job = None
        if self.closing:
            self.root.destroy()
            return
        if stopped and kind == "plan":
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
        self.update_controls()
        self.root.after(25, self.poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--warm-ocr", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir = args.output_dir.resolve()
    root = tk.Tk()
    Panel(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
