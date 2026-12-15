"""Three user-paced, one-utterance trials. No audio files or transcripts."""

import argparse
import json
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .session import STOP_CODEWORD, VoiceSession


def run(
    model, spotter_model=None, phrase="stop", sensitive_stop=False, prefer_16khz=False
):
    codeword = phrase == "red-panda"
    if codeword and not spotter_model:
        raise ValueError("The red-panda check requires --spotter-model.")
    root = tk.Tk()
    command = STOP_CODEWORD.title() if codeword else "Glide " + phrase
    root.title("Glide   /   Single-attempt voice check")
    root.geometry("580x350")
    session = VoiceSession(
        model,
        vocabulary="catalog",
        diagnostics=True,
        playback_gain_db=-14,
        spotter_model=spotter_model,
        sensitive_stop=sensitive_stop,
        codeword_stop=codeword,
        prefer_16khz=prefer_16khz,
    )
    panel = ttk.Frame(root, padding=22)
    panel.pack(fill="both", expand=True)
    progress = tk.StringVar(value="Three trials  ·  One phrase per trial")
    ttk.Label(panel, textvariable=progress, font=("TkDefaultFont", 14, "bold")).pack(
        anchor="w"
    )
    instruction = tk.StringVar(
        value=f"Enable the microphone and speaker for three local trials. Each trial starts when you click. Say “{command}” once when the spoken check starts or the cue says “Say”. Do not repeat it. Only levels, timing, counts and match categories are logged."
    )
    ttk.Label(panel, textvariable=instruction, wraplength=530, justify="left").pack(
        anchor="w", pady=14
    )
    cue = tk.Label(
        panel,
        text="Microphone off",
        font=("TkDefaultFont", 16, "bold"),
        bg="#e4e9e6",
        fg="#244138",
        pady=10,
    )
    cue.pack(fill="x")
    controls = ttk.Frame(panel)
    controls.pack(side="bottom", fill="x")
    stage = "off"
    deadline = time.monotonic() + 180
    target = None
    before = 0
    results = []
    started = 0

    def finish(info):
        nonlocal stage, deadline
        session.close()
        stage = "finished"
        deadline = time.monotonic() + 35
        instruction.set(info)
        cue.configure(text="Microphone off", bg="#e4e9e6", fg="#244138")
        action.configure(state="disabled")
        cancel.configure(text="Close")
        print(
            json.dumps(
                {
                    "protocol": phrase,
                    "prefer_16khz": prefer_16khz,
                    "trials": results,
                    "complete": len(results) == 3,
                }
            ),
            flush=True,
        )

    def ready():
        nonlocal stage, deadline
        progress.set(f"Trial {len(results) + 1} of 3")
        stage = "ready"
        deadline = time.monotonic() + 55
        action.configure(text=f"Start trial {len(results) + 1}", state="normal")
        action.focus_set()
        instruction.set(
            f"Select Start when ready. At the start of the spoken check or the “Say” cue, say “{command}” just once, and pause. A missed attempt will time out automatically."
        )
        cue.configure(text="Microphone on   ·   Ready", bg="#e4e9e6", fg="#244138")

    def start():
        nonlocal stage, target, deadline, before
        if stage == "off":
            stage = "opening"
            action.configure(state="disabled")
            cue.configure(text="Starting local recognition…")
            deadline = time.monotonic() + 25
            session.start(consent=True)
        elif stage == "ready":
            stage = "queued"
            deadline = time.monotonic() + 18
            action.configure(state="disabled")
            target = threading.Event()
            session.arm(target)
            before = session.filtered_frames
            cue.configure(text="Wait for green…")
            session.speak("audio_check", consent=True)

    def record(event=None):
        nonlocal stage, deadline
        in_playback = bool(
            event and event.speech_interrupted and target.is_set() and stage == "cue"
        )
        codeword_received = getattr(event, "codeword_stop", False)
        interrupted = in_playback and (not codeword or codeword_received)
        diagnostics = session.diagnostics()
        session.disarm()
        session.silence()
        row = {
            "trial": len(results) + 1,
            "outcome": (
                "different_stop"
                if in_playback and not interrupted
                else "outside_playback"
                if event and not in_playback
                else diagnostics.outcome()
            ),
            "codeword_candidate": getattr(diagnostics, "codeword_candidate", False),
            "codeword_stop": codeword_received,
            "codeword_open_confirmed": getattr(event, "codeword_open_confirmed", False),
            "frames": diagnostics.frames,
            "signal_frames": diagnostics.signal_frames,
            "gaps": diagnostics.gaps,
            "device_overflow_gaps": getattr(diagnostics, "device_overflow_gaps", 0),
            "device_status_gaps": getattr(diagnostics, "device_status_gaps", 0),
            "queue_full_gaps": getattr(diagnostics, "queue_full_gaps", 0),
            "max_queue_wait_ms": getattr(diagnostics, "max_queue_wait_ms", 0),
            "max_worker_ms": getattr(diagnostics, "max_worker_ms", 0),
            "input_rate_hz": getattr(diagnostics, "input_rate_hz", 0),
            "peak_dbfs": diagnostics.peak_dbfs,
            "duck_requested": diagnostics.ducked,
            "interrupted": interrupted,
            "corroborated": bool(event and event.corroborated),
            "precautionary": bool(event and event.precautionary),
            "noise_confirmed": bool(getattr(event, "noise_confirmed", False)),
            "echo_available": session.echo_available,
            "filtered_frames": max(0, session.filtered_frames - before),
        }
        if interrupted:
            row["cue_to_receipt_ms"] = round((time.monotonic() - started) * 1000)
        results.append(row)
        # Flush each observation so an interrupted session keeps its partial results.
        print(json.dumps(row), flush=True)
        count = sum(r["interrupted"] for r in results)
        progress.set(f"{count} of {len(results)} interrupted playback")
        if len(results) == 3:
            finish(
                "Trials complete. The count includes only cancellations during active audio playback."
            )
        else:
            prior = (
                "Stop registered." if interrupted else "No in-playback Stop registered."
            )
            ready()
            if not interrupted:
                prior += " " + row["outcome"].replace("_", " ").capitalize() + "."
            progress.set(f"{prior}   ·   {count}/{len(results)} so far")

    def tick():
        nonlocal stage, deadline, started
        now = time.monotonic()
        while not session.events.empty() and stage != "finished":
            event = session.events.get_nowait()
            if event.kind == "ready" and stage == "opening":
                if not session.echo_available:
                    finish("The playback reference is unavailable.")
                else:
                    ready()
            elif event.kind in {"error", "speech_error"}:
                finish("Audio device unavailable. Close the check and try again.")
            elif (
                event.kind == "stop"
                and event.target is target
                and stage in ("queued", "cue")
            ):
                record(event)
        if stage == "queued" and session.playing():
            stage = "cue"
            started = now
            deadline = now + 7
            cue.configure(text=f"Say “{command}” ONCE", fg="white", bg="#096c50")
        elif now >= deadline:
            if stage == "finished":
                root.destroy()
                return
            if stage == "cue":
                record()
            else:
                finish("Time expired. Close this window to end the check.")
        root.after(35, tick)

    action = ttk.Button(controls, text="Enable microphone and speaker", command=start)
    action.pack(side="left")
    cancel = ttk.Button(controls, text="Cancel", command=root.destroy)
    cancel.pack(side="right")
    action.focus_set()
    root.bind("<Escape>", lambda _: root.destroy())
    root.after(35, tick)
    try:
        root.mainloop()
    finally:
        session.close()
    return 0 if len(results) == 3 and all(r["interrupted"] for r in results) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument(
        "--phrase", choices=("stop", "cancel", "red-panda"), default="stop"
    )
    parser.add_argument("--sensitive-stop", action="store_true")
    parser.add_argument(
        "--prefer-16khz",
        action="store_true",
        help="Request 16 kHz mono capture when supported by the input device.",
    )
    args = parser.parse_args()
    raise SystemExit(
        run(
            args.model,
            args.spotter_model,
            args.phrase,
            args.sensitive_stop,
            args.prefer_16khz,
        )
    )
