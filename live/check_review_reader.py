"""Exercise optional local crop reading in the actual Tk preview review."""

import argparse
import json
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from .check import require
from .panel import Studio
from .preview import Preview
from .vlm import CropWorker, crop_control


def check(args):
    reports = []
    workers = []
    crops = []
    hold = False

    class TrackedWorker(CropWorker):
        def __init__(self, *values):
            super().__init__(*values)
            workers.append(self)

        def send(self, png):
            crops.append(png)
            return super().send(png)

        def poll(self):
            return None if hold else super().poll()

    root = tk.Tk()
    root.withdraw()
    ui = Studio(root, args)

    def until(condition):
        deadline = time.monotonic() + 120
        while not condition():
            root.update()
            if time.monotonic() > deadline:
                raise TimeoutError(ui.status.get())
            time.sleep(0.01)

    with patch("live.review_reader.CropWorker", TrackedWorker):
        try:
            ui.app.set("Directory")
            ui.sample()
            ui.plan.invoke()
            until(lambda: ui.stop is None)
            approved = ui.preview
            require(
                approved and approved.review[0].text_label == "Staff", ui.status.get()
            )
            require(not workers, "transcription started before request")
            require(ui.read_controls.winfo_manager() == "grid", "read button missing")
            ui.read_button.invoke()
            until(lambda: ui.read_request is None)
            require(
                ui.read_status.get() == "AI read “Staff”. Matches “Staff”.",
                ui.read_status.get(),
            )
            expected_crop = crop_control(approved.review[0].png, approved.review[0].box)
            require(
                crops == [expected_crop] and expected_crop != approved.review[0].png,
                "wrong crop sent",
            )
            require(
                ui.preview is approved and ui.run.instate(["!disabled"]),
                "read changed authorization",
            )
            reports.append(ui.read_status.get())

            # A deliberately mislabeled review must display the discrepancy.
            ui.preview = Preview(
                approved.task,
                [("Equipment", *approved.steps[0][1:])],
                approved.final,
                review=[replace(approved.review[0], text_label="Equipment")],
                result_png=approved.result_png,
            )
            ui.review_step(0)
            ui.read_button.invoke()
            until(lambda: ui.read_request is None)
            require(
                ui.read_status.get() == "AI read “Staff”. Expected “Equipment”.",
                ui.read_status.get(),
            )
            reports.append(ui.read_status.get())

            require(
                workers[-1].last_cached, "identical crop did not reuse transcription"
            )
            ui.preview = approved
            ui.review_step(0)
            hold = True
            interrupts = ["navigate", "stop"]
            if ui.voice is not None:
                from voice import VoiceEvent

                require(not ui.listen.get(), "microphone defaulted on")
                with patch.object(
                    ui.voice,
                    "start",
                    side_effect=lambda *, consent: (
                        ui.voice.events.put(VoiceEvent("ready")) if consent else None
                    ),
                ):
                    ui.mic.invoke()
                interrupts.append("voice")
            for interrupt in interrupts:
                count = len(crops)
                ui.read_button.invoke()
                token = ui.read_request[0]
                until(lambda count=count: len(crops) > count)
                child = workers[-1].child
                if interrupt == "navigate":
                    ui.review_next.invoke()
                    # A late result for the old annotated frame can already be queued.
                    ui.messages.put(("read", (token, "stale completion", None)))
                    until(lambda child=child: child.poll() is not None)
                    require(
                        not ui.read_controls.winfo_manager(),
                        "multiword step exposed reading",
                    )
                    require(not ui.read_status.get(), "stale result displayed")
                    ui.review_prev.invoke()
                else:
                    if interrupt == "voice":
                        ui.voice.replay(
                            Path(__file__).resolve().parents[1]
                            / "voice/fixtures/stop.wav"
                        )
                        require(token.is_set(), "consented voice Stop missed the read")
                    else:
                        ui.cancel_button.invoke()
                    until(
                        lambda child=child: (
                            child.poll() is not None and ui.read_request is None
                        )
                    )
                    require(
                        ui.read_status.get() == "Visual read stopped.", "Stop failed"
                    )
                require(ui.preview is approved, "reading consumed approval")

            args.planner_python = Path("unavailable-for-replay")
            ui.run.invoke()
            until(lambda: ui.stop is None)
            require(ui.status.get().startswith("Replay matched in"), ui.status.get())
            require(
                ui.preview is None and ui.run.instate(["disabled"]),
                "replay retained approval",
            )
            ui.preview = approved  # Restore only to exercise closing with a child.
            ui.review_step(0)
            count = len(crops)
            ui.read_button.invoke()
            until(lambda count=count: len(crops) > count)
            last = workers[-1].child
            ui.close()
            until(ui.reader.closed.is_set)
            require(last.poll() is not None, "closing left a VLM worker")
            print(
                json.dumps(
                    {
                        "reads": reports,
                        "crop_only": True,
                        "repeat_read_cached": True,
                        "voice_stop_checked": "voice" in interrupts,
                        "navigation_discarded": True,
                        "stop_and_close_reaped_children": True,
                        "one_use_replay": True,
                    }
                ),
                flush=True,
            )
        finally:
            if not ui.closing:
                ui.close()
                until(ui.reader.closed.is_set)
            root.update()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "planner-python", "tessdata", "vlm-python", "model-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speech-model", type=Path)
    check(parser.parse_args())
