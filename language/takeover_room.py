"""Attended, app-scoped takeover check. No screen or audio capture."""

import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from native.stop_key import SHORTCUT, GlobalStop
from native.takeover import TakeoverStop

PROMPTS = (
    ("pointer", "Move the pointer inside this window"),
    ("space", "Press Space once"),
    ("shortcut", "Press " + SHORTCUT),
)


def run(args, trial):
    prompts = PROMPTS[:1] if args.pointer_only else PROMPTS
    if sys.platform != "win32" or not args.edge:
        raise SystemExit("Use Windows and --edge for the attended check.")
    root = tk.Tk()
    root.title("Glide · Take back control")
    root.configure(bg="#eef4f0")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    root.geometry(
        f"600x310+{max(0, (root.winfo_screenwidth() - 600) // 2)}+{max(0, (root.winfo_screenheight() - 310) // 2)}"
    )
    header = tk.Label(root, font=("Segoe UI", 15, "bold"), bg="#eef4f0", fg="#17342e")
    header.pack(pady=(16, 8))
    cue = tk.Label(root, font=("Segoe UI", 14, "bold"), width=46, height=3)
    cue.pack(fill="x", padx=22)
    info = tk.Label(
        root,
        font=("Segoe UI", 11),
        wraplength=550,
        justify="center",
        bg="#eef4f0",
        fg="#17342e",
        height=4,
    )
    info.pack(pady=5)
    messages = queue.Queue()
    results = []
    cancel = threading.Event()
    observed = threading.Event()
    green = threading.Event()
    running = ended = False
    deadline = time.monotonic() + 110
    worker = None

    class Pending:
        target = None

        def is_set(self):
            return cancel.is_set() or (self.target is not None and self.target.is_set())

    def check(kind):
        pending = Pending()
        row = {"cue": kind, "observed": False, "stop_received": False}

        def checkpoint():
            binding = None
            try:
                if kind == "shortcut":
                    pending.target = threading.Event()
                    binding = GlobalStop(pending.target.set).start()
                else:
                    pending.target = TakeoverStop()
                messages.put(("go", None))
                if not green.wait(3):
                    raise RuntimeError("No cue")
                start = time.monotonic()
                while not pending.is_set() and time.monotonic() - start < 12:
                    time.sleep(0.005)
                row["cue_to_stop_ms"] = round((time.monotonic() - start) * 1000)
                row["stop_received"] = pending.is_set() and not cancel.is_set()
                if kind != "shortcut":
                    row["stop_received"] &= pending.target.reason == "input"
                row["observed"] = (
                    row["stop_received"] if kind == "shortcut" else observed.wait(0.45)
                )
                if not row["stop_received"]:
                    pending.target.set()  # timeout also withholds the pending click
                time.sleep(0.12)
            finally:
                if binding is not None:
                    binding.close()
                if isinstance(pending.target, TakeoverStop):
                    pending.target.close()

        try:
            row["delivery"] = trial(args, pending, checkpoint)
            row["passed"] = bool(
                row["observed"]
                and row["stop_received"]
                and row["delivery"]["final_outcome"] == "stopped"
            )
        except Exception as error:  # noqa: BLE001 - report a failed trial without private details
            row.update(passed=False, error=type(error).__name__)
        messages.put(("result", row))

    def start():
        nonlocal running, worker
        if running or ended:
            return
        running = True
        green.clear()
        observed.clear()
        start_button.configure(state="disabled")
        root.focus_set()
        cue.configure(
            text="Preparing a sample pin…\nWait for green.", bg="white", fg="#17342e"
        )
        info.configure(
            text="Keep your hands still until the instruction turns green. Esc ends the check."
        )
        worker = threading.Thread(target=check, args=(prompts[len(results)][0],))
        worker.start()

    def ready():
        header.configure(
            text=f"Take back control   ·   {len(results) + 1} of {len(prompts)}"
        )
        cue.configure(
            text=prompts[len(results)][1] + "\nwhen the panel turns green",
            bg="white",
            fg="#17342e",
        )
        info.configure(
            text="Try to interrupt a pending simulator click. Only activity timing and pass/fail are kept. No microphone, screen capture or interaction with your apps."
        )
        start_button.configure(state="normal", text="I agree · Start this check")

    def observe(kind):
        if running and green.is_set() and prompts[len(results)][0] == kind:
            observed.set()

    def close():
        cancel.set()
        green.set()
        root.destroy()

    def tick():
        nonlocal running, ended, deadline
        if time.monotonic() > deadline:
            close()
            return
        while not messages.empty():
            kind, data = messages.get()
            if kind == "go":
                cue.configure(text=prompts[len(results)][1], bg="#0c704f", fg="white")
                root.update_idletasks()
                green.set()
            else:
                running = False
                results.append(data)
                if len(results) == len(prompts):
                    ended = True
                    deadline = time.monotonic() + 5
                    header.configure(text="Check complete")
                    cue.configure(
                        text=f"{sum(r['passed'] for r in results)} of {len(prompts)} verified",
                        bg="white",
                        fg="#17342e",
                    )
                    info.configure(text="This window will close automatically.")
                else:
                    ready()
                    info.configure(
                        text=(
                            "Verified."
                            if data["passed"]
                            else "Previous interruption unconfirmed."
                        )
                        + " Start the next check when ready. Esc ends the test."
                    )
        root.after(12, tick)

    start_button = ttk.Button(root, command=start)
    start_button.pack(ipadx=14, ipady=5)
    root.bind("<Motion>", lambda _: observe("pointer"))
    root.bind("<KeyPress-space>", lambda _: observe("space"))
    root.bind("<Escape>", lambda _: close())
    root.protocol("WM_DELETE_WINDOW", close)
    ready()
    root.lift()
    root.after(12, tick)
    root.mainloop()
    cancel.set()
    green.set()
    if worker:
        worker.join()
    return {
        "source": "attended Windows session",
        "trials": results,
        "verified": len(results) == len(prompts) and all(r["passed"] for r in results),
    }
