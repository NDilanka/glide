"""Drive the language panel with local WAVs and real planning. No audio devices."""

import argparse
import tempfile
import time
import tkinter as tk
from pathlib import Path

from panel import Panel

FIXTURES = Path(__file__).resolve().parents[1] / "voice" / "fixtures"


def check(args):
    root = tk.Tk()
    root.withdraw()
    args.vocabulary = "catalog"
    panel = Panel(root, args)

    def settle():
        deadline = time.monotonic() + 100
        while panel.job is not None:
            root.update()
            time.sleep(0.025)
            if time.monotonic() > deadline:
                raise TimeoutError("Planner timed out")

    try:
        if panel.listen.get() or panel.playback.get():
            raise RuntimeError("Audio enabled at startup")
        # Simulate consent state without invoking the device callback.
        panel.listen.set(True)
        voice = panel.voice
        voice.replay(FIXTURES / "dictate.wav")
        panel.poll_audio()
        if panel.input.get() != "archive atlas" or panel.job or panel.actions:
            raise RuntimeError("Dictation must only create a draft")
        panel.plan_button.invoke()
        stop = panel.job[1]
        voice.replay(FIXTURES / "stop.wav")
        panel.poll_audio()
        settle()
        if not stop.is_set() or panel.actions:
            raise RuntimeError("Cancelled proposal was displayed")
        panel.plan_button.invoke()
        settle()
        if panel.actions != [{"verb": "archive", "target": "atlas"}]:
            raise RuntimeError(panel.status.get())
        voice.replay(FIXTURES / "approval.wav")
        panel.poll_audio()
        if panel.job or not panel.actions:
            raise RuntimeError("Voice authorization was accepted")
        voice.replay(FIXTURES / "dictate-pin.wav")
        panel.poll_audio()
        if panel.input.get() != "pin coral" or panel.actions:
            raise RuntimeError("Voice edit retained a stale plan")
        print(
            "PASS: voice draft, planner interruption, spoken approval rejected, edit invalidation"
        )
    finally:
        panel.close()
        if panel.job is not None:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("model", "planner-python", "speech-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        args.output_dir = Path(temp)
        check(args)
