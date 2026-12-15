"""Run an attended microphone and speaker check with a synthetic task."""

import argparse
import queue
import sys
import threading
import time
from pathlib import Path

from .session import SIGNAL_DBFS, VoiceSession

CONSENT = (
    "This check uses the default microphone and speaker to test two fixed phrases. "
    "It runs a synthetic task and saves no audio or transcripts."
)
EXPECTED_DRAFT = "archive atlas"
SHUTDOWN_TIMEOUT = 26


def wait_for_voice(session, accept, timeout, cancelled):
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        if cancelled.is_set():
            raise InterruptedError("Audio check cancelled.")
        try:
            event = session.events.get(timeout=min(remaining, 0.1))
        except queue.Empty:
            continue
        if event.kind in ("error", "speech_error"):
            raise RuntimeError(event.text)
        if accept(event):
            return event
    raise TimeoutError


def verify(session, report, cancelled, playback_ready=None):
    stop = threading.Event()
    task = None
    phase = "microphone startup"
    try:
        report("Starting the local microphone…")
        session.start(consent=True)
        wait_for_voice(session, lambda event: event.kind == "ready", 20, cancelled)

        phase = "draft"
        report("Say “Glide plan archive Atlas,” then pause.")
        draft_started = time.perf_counter()
        wait_for_voice(
            session,
            lambda event: (
                event.kind == "dictation"
                and session.is_current(event)
                and event.text == EXPECTED_DRAFT
            ),
            35,
            cancelled,
        )
        draft_ms = (time.perf_counter() - draft_started) * 1000

        if playback_ready is not None:
            phase = "Start playback"
            report(
                "Draft verified. Choose Start playback when ready. The microphone stays on. Wait for the green cue."
            )
            deadline = time.monotonic() + 60
            while not playback_ready.wait(0.05):
                if cancelled.is_set():
                    raise InterruptedError("Audio check cancelled.")
                if time.monotonic() > deadline:
                    raise TimeoutError

        active = threading.Event()
        halted = queue.SimpleQueue()

        def simulated_task():
            active.set()
            if stop.wait(SHUTDOWN_TIMEOUT):
                halted.put(time.perf_counter())

        phase = "spoken interruption"
        session.arm(stop)
        task = threading.Thread(target=simulated_task, daemon=True)
        task.start()
        if not active.wait(timeout=1):
            raise RuntimeError("The synthetic task could not start.")
        report(
            "Draft verified. Say “Glide stop” as soon as you hear the status announcement."
        )
        announcement_queued = time.perf_counter()
        session.speak("audio_check", consent=True)
        event = wait_for_voice(
            session,
            lambda item: item.kind == "stop" and item.target is stop,
            SHUTDOWN_TIMEOUT - 1,
            cancelled,
        )
        halted_at = halted.get(timeout=1)
        summary = (
            f"Draft prompt to recognition   {draft_ms:.0f} ms\n"
            f"Announcement request to task cancellation   "
            f"{(halted_at - announcement_queued) * 1000:.0f} ms"
        )
        if not event.speech_interrupted or event.speech_started_at is None:
            return (
                False,
                f"Stop cancelled the task outside the active playback window.\n{summary}",
            )
        summary += (
            f"\nSpeaker playback to task cancellation   "
            f"{(halted_at - event.speech_started_at) * 1000:.0f} ms\n"
            f"Recognition   {'stable partial' if event.partial_stop else 'final utterance'}"
        )
        return (
            True,
            f"PASS. Stop interrupted the spoken status and cancelled the synthetic task.\n{summary}",
        )
    except TimeoutError:
        message = f"Timed out waiting for {phase}."
        if phase != "microphone startup":
            if session.diagnostics().peak_dbfs >= SIGNAL_DBFS:
                message += " The microphone detected sound."
            else:
                message += " The microphone level stayed quiet."
        return False, message
    except (InterruptedError, RuntimeError, queue.Empty) as exc:
        return False, str(exc) or f"Failed while checking {phase}."
    finally:
        stop.set()
        session.close()
        if task is not None:
            task.join(timeout=1)


def terminal(model, vocabulary="open", playback_gain_db=-16.0):
    if not sys.stdin.isatty():
        print("This check requires an interactive terminal or the --gui option.")
        return 2
    print(CONSENT)
    try:
        if input("Type YES to enable both devices: ").strip() != "YES":
            print("Audio devices were left off.")
            return 2
        session = VoiceSession(
            model,
            vocabulary=vocabulary,
            diagnostics=True,
            playback_gain_db=playback_gain_db,
        )
        success, result = verify(
            session, lambda text: print(text, flush=True), threading.Event()
        )
    except (EOFError, KeyboardInterrupt):
        print("\nAudio check cancelled.")
        return 2
    print(result)
    return 0 if success else 1


def gui(model, vocabulary="open", playback_gain_db=-16.0):
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title("Glide voice check")
    root.geometry("560x345")
    root.resizable(False, False)
    content = ttk.Frame(root, padding=20)
    content.pack(fill="both", expand=True)
    message = tk.StringVar(root, value=CONSENT)
    ttk.Label(content, textvariable=message, wraplength=475, justify="left").pack(
        anchor="w", fill="x"
    )
    microphone = tk.StringVar(root, value="Microphone off")
    ttk.Label(content, textvariable=microphone).pack(anchor="w", pady=(18, 4))
    meter = ttk.Progressbar(content, maximum=60)
    meter.pack(fill="x")
    recognition = tk.StringVar(root)
    ttk.Label(content, textvariable=recognition).pack(anchor="w", pady=(5, 0))
    controls = ttk.Frame(content)
    controls.pack(side="bottom", fill="x")

    cue = tk.Label(content, text="", font=("TkDefaultFont", 14, "bold"), pady=8)
    cue.pack(fill="x", pady=(8, 0))
    playback_ready = threading.Event()
    notifications = queue.SimpleQueue()
    cancelled = threading.Event()
    result_code = 2
    worker = None
    session = VoiceSession(
        model,
        vocabulary=vocabulary,
        diagnostics=True,
        playback_gain_db=playback_gain_db,
    )
    consent_timer = result_timer = poll_timer = None

    def close():
        cancelled.set()
        for timer in (consent_timer, result_timer, poll_timer):
            if timer is not None:
                root.after_cancel(timer)
        root.destroy()

    def start():
        nonlocal consent_timer, worker
        root.after_cancel(consent_timer)
        consent_timer = None
        enable.configure(state="disabled")

        def run():
            success, result = verify(
                session,
                lambda text: notifications.put((None, text)),
                cancelled,
                playback_ready,
            )
            notifications.put((success, result))

        worker = threading.Thread(target=run, name="glide-attended-check")
        worker.start()

    def poll():
        nonlocal result_code, result_timer, poll_timer
        if worker is not None:
            if session.playing():
                cue.configure(text="Say “Glide stop” NOW", bg="#0b684c", fg="white")
            else:
                cue.configure(text="", bg=content.winfo_toplevel().cget("bg"))
            observed = session.diagnostics()
            meter.configure(
                value=max(0, 60 + observed.level_dbfs, float(meter["value"]) - 6)
            )
            microphone.set(
                "Microphone signal detected"
                if observed.has_signal
                else "Microphone quiet"
            )
            recognition.set(
                {
                    None: "Waiting for a command",
                    True: "Command matched",
                    False: "Sound heard. No command matched.",
                }[observed.matched]
            )
        while True:
            try:
                success, text = notifications.get_nowait()
            except queue.Empty:
                break
            print(text, flush=True)
            message.set(text)
            if success is None and "Choose Start playback" in text:
                enable.configure(text="Start playback", state="normal", command=play)
            if success is not None:
                cue.configure(text="")
                enable.configure(state="disabled")
                result_code = 0 if success else 1
                microphone.set("Microphone off")
                meter.configure(value=0)
                recognition.set("")
                stop_button.configure(text="Close")
                result_timer = root.after(45_000, close)
                return
        poll_timer = root.after(50, poll)

    def play():
        enable.configure(state="disabled")
        playback_ready.set()

    enable = ttk.Button(controls, text="Enable microphone and speaker", command=start)
    enable.pack(side="left")
    stop_button = ttk.Button(controls, text="Cancel", command=close)
    stop_button.pack(side="right")
    root.protocol("WM_DELETE_WINDOW", close)
    consent_timer = root.after(180_000, close)
    poll_timer = root.after(50, poll)
    root.mainloop()
    if worker is not None:
        worker.join(timeout=2)
    return result_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument(
        "--gui", action="store_true", help="Show the consent and test window"
    )
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="Use the limited alpha catalog vocabulary",
    )
    parser.add_argument(
        "--playback-gain-db",
        default=-16.0,
        type=float,
        help="Attenuation during listening from -36 to 0 dB (default: -16)",
    )
    args = parser.parse_args()
    if not -36 <= args.playback_gain_db <= 0:
        parser.error("--playback-gain-db must be between -36 and 0")
    run = gui if args.gui else terminal
    return run(
        args.model,
        vocabulary="catalog" if args.catalog else "open",
        playback_gain_db=args.playback_gain_db,
    )


if __name__ == "__main__":
    raise SystemExit(main())
