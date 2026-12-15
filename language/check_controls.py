"""Use generated voice samples, a real model and hidden controls to verify interruption."""

import argparse
import json
import platform
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from check_panel import require
from check_speech_panel import FIXTURES
from panel import Panel


def check(args):
    root = tk.Tk()
    root.withdraw()
    args.vocabulary = "catalog"
    panel = Panel(root, args)

    def settle():
        deadline = time.monotonic() + 90
        while panel.job is not None:
            root.update()
            time.sleep(0.02)
            if time.monotonic() > deadline:
                raise TimeoutError(panel.status.get())

    def replay(name):
        panel.voice.replay(FIXTURES / (name + ".wav"))
        panel.poll_audio()

    try:
        with patch.object(tk.Toplevel, "attributes", return_value=None):
            panel.open_controls()
            panel.floating.withdraw()
        require(
            not panel.preload.get()
            and not panel.listen.get()
            and not panel.hands_free.get(),
            "Opt-in required",
        )
        panel.input.set("Pin")
        panel.prepare_model()
        require(panel.local_session is None, "Unexpected process")
        panel.preload_button.invoke()
        first = panel.local_session._child
        require(
            first and not panel.job and not panel.actions,
            "Loading should only prepare weights",
        )
        panel.input.set("Pin Coral")
        panel.plan_button.invoke()
        stopped = panel.job[1]
        panel.float_stop.invoke()
        settle()
        first.wait(timeout=5)
        require(stopped.is_set() and not panel.actions, "Detached Stop failed")
        if platform.system() == "Windows":
            choice = panel.key_choice
            require(not choice.enabled.get(), "Shortcut must start off")
            choice.invoke()
            require(choice.binding is not None, panel.status.get())
            panel.plan_button.invoke()
            pending = panel.job[1]
            binding = choice.binding
            binding._api.post_probe(binding._thread.native_id)
            require(pending.wait(2), "Windows shortcut callback failed")
            settle()
            require(not panel.actions, "Shortcut left a plan armed")
            panel.floating.destroy()
            require(choice.binding is None, "Shortcut was not released")
        panel.vocabulary_button.invoke()
        panel.hands_button.invoke()
        panel.listen.set(True)
        panel.update_controls()
        replay("hands-free-download")
        require(
            panel.input.get() == "download lemon"
            and not panel.job
            and not panel.actions,
            "Idle hands-free draft",
        )
        panel.plan_button.invoke()
        original = panel.job[1]
        replay("hands-free-change")
        settle()
        require(
            original.is_set()
            and panel.input.get() == "archive atlas"
            and not panel.actions
            and not panel.job,
            "Revision was lost or executed",
        )
        panel.plan_button.invoke()
        settle()
        require(
            panel.actions == [{"verb": "archive", "target": "atlas"}],
            "Replacement proposal failed",
        )
        panel.input.set("Pin Coral")
        panel.plan_button.invoke()
        replay("hands-free-change")
        panel.listen.set(False)
        panel.audio_consent()
        settle()
        require(
            panel.input.get() == "Pin Coral"
            and not panel.actions
            and not list(args.output_dir.iterdir()),
            "Mute did not revoke stale revision",
        )
        return {
            "platform": platform.system(),
            "source": "synthetic local WAVs",
            "preload_only": True,
            "floating_stop": True,
            "shortcut_message": platform.system() == "Windows",
            "idle_draft": "download lemon",
            "original_cancelled": True,
            "revision": "archive atlas",
            "replanned_manually": True,
            "mute_discards_queued_revision": True,
            "dispatches": 0,
        }
    finally:
        panel.close()
        if panel.job:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "planner-python", "speech-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        args.output_dir = Path(folder)
        print(json.dumps(check(args), indent=2))
