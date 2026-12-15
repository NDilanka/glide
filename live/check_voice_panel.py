"""Check voice Stop in an invisible live lab using local WAV input."""

import argparse
import time
import tkinter as tk
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from voice import VoiceEvent

from .check import require
from .panel import Studio
from .stream import Stream

FIXTURES = Path(__file__).resolve().parents[1] / "voice" / "fixtures"


def check(args):
    root = tk.Tk()
    root.withdraw()
    ui = Studio(root, args)
    voice = ui.voice

    def wait_until(condition):
        deadline = time.monotonic() + 100
        while not condition():
            root.update()
            if time.monotonic() > deadline:
                raise TimeoutError(ui.status.get())
            time.sleep(0.025)

    def replay(sample):
        voice.replay(FIXTURES / f"{sample}.wav")

    def listening():
        return ui.voice_status.get().startswith("Listening locally")

    @contextmanager
    def hold_delivery(button):
        arrived, release = Event(), Event()
        deliveries = []
        commit = Stream.commit

        def held_commit(stream, *values):
            arrived.set()
            if not release.wait(45):
                raise TimeoutError("No voice check result at delivery")
            committed = commit(stream, *values)
            if committed:
                deliveries.append(committed)
            return committed

        with patch.object(Stream, "commit", held_commit):
            try:
                button.invoke()
                wait_until(lambda: arrived.is_set() or ui.stop is None)
                require(arrived.is_set() and ui.stop is not None, ui.status.get())
                yield release, deliveries
            finally:
                release.set()
                if ui.stop is not None:
                    ui.cancel()
                    wait_until(lambda: ui.stop is None)

    def assert_stop(release, deliveries, sample):
        stop = ui.stop
        started = time.perf_counter()
        replay(sample)
        milliseconds = round((time.perf_counter() - started) * 1000)
        require(stop.is_set(), "Recognition did not set the worker's Stop event")
        wait_until(lambda: "Voice Stop heard" in ui.status.get())
        release.set()
        wait_until(lambda: ui.stop is None)
        require(not deliveries, "A browser action was delivered after Stop")
        require(ui.status.get() == "Stopped by voice.", ui.status.get())
        require(
            ui.preview is None and ui.run.instate(["disabled"]),
            "Approval remained available",
        )
        return milliseconds

    def ready(*, consent):
        require(consent is True, "Capture start lacked consent")
        # Simulate the capture-ready signal. All commands still come from Vosk.
        voice.events.put(VoiceEvent("ready"))

    try:
        with patch.object(voice, "start", side_effect=ready) as start_input:
            require(
                not ui.listen.get() and ui.voice_status.get() == "Microphone off",
                "Microphone defaulted to on",
            )
            start_input.assert_not_called()
            if hasattr(ui, "key_choice"):
                choice = ui.key_choice
                require(not choice.enabled.get(), "Windows shortcut enabled by default")
                choice.invoke()
                binding = choice.binding
                require(binding is not None, ui.status.get())
                with hold_delivery(ui.plan) as (release, deliveries):
                    binding._api.post_probe(binding._thread.native_id)
                    require(ui.stop.wait(2), "Shortcut failed to set Stop")
                    release.set()
                    wait_until(lambda: ui.stop is None)
                    require(not deliveries and ui.preview is None, "Late delivery")
                    require(ui.status.get() == "Stopped.", ui.status.get())
                choice.invoke()
                require(choice.binding is None, "Shortcut stayed enabled")
                print("PASS: Windows queue message stopped a pending Live lab action before delivery.")
            with hold_delivery(ui.plan) as (release, deliveries):
                replay("stop")
                require(not ui.stop.is_set(), "Voice stopped a preview without consent")
                ui.mic.invoke()
                start_input.assert_called_once_with(consent=True)
                wait_until(listening)
                for sample in ("approval", "dictate", "near-negated"):
                    replay(sample)
                    require(not ui.stop.is_set(), f"Unexpected Stop from {sample}")
                preview_ms = assert_stop(release, deliveries, "stop")

            ui.plan.invoke()
            wait_until(lambda: ui.stop is None)
            approved = ui.preview
            require(
                approved is not None and ui.run.instate(["!disabled"]), ui.status.get()
            )
            original_task = ui.task.get()
            for sample in ("approval", "dictate", "stop"):
                replay(sample)
            wait_until(voice.events.empty)
            require(
                ui.stop is None
                and ui.preview is approved
                and ui.task.get() == original_task,
                "Idle voice changed the instruction or started a replay",
            )

            args.planner_python = Path("deliberately-unavailable")
            with hold_delivery(ui.run) as (release, deliveries):
                ui.mic.invoke()
                require(
                    not ui.listen.get() and ui.voice_status.get() == "Microphone off",
                    "Microphone stayed enabled",
                )
                replay("stop")
                require(not ui.stop.is_set(), "Voice stopped a replay after revocation")
                ui.mic.invoke()
                wait_until(listening)
                replay_ms = assert_stop(release, deliveries, "stop-slt")
            print(
                "PASS: Voice Stop cancelled preview and replay before delivery "
                f"({preview_ms} and {replay_ms} ms WAV processing)."
            )
            print("PASS: Opt-in and revocation. Draft and replay approval stayed manual.")
    finally:
        ui.close()
    try:
        replay("stop")
    except RuntimeError:
        print("PASS: The voice session closed with the lab.")
    else:
        raise AssertionError("Voice session survived lab close")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("model", "planner-python", "tessdata", "speech-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    check(parser.parse_args())
