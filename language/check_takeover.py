"""Verify takeover at the last pin click in the disposable Notes simulator."""

import argparse
import json
import platform
import time
from pathlib import Path
from unittest.mock import patch

from runtime_host import execute_plan

from native.takeover import TakeoverStop, windows_reader
from sim import goals

ACTIONS = [{"verb": "pin", "target": "coral"}, {"verb": "archive", "target": "atlas"}]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def trial(args, stop, checkpoint, *, approve=False):
    original = goals.run_glide
    reached = False

    def gate(process, page, label, arm, execute, deadline, window, **kwargs):
        nonlocal reached
        if label == "Pin":
            if getattr(args, "pointer_only", False):
                # Give the participant time before starting the controller's
                # four-second freshness budget. Require an already latched
                # cancellation before this final dispatch challenge.
                reached = True
                checkpoint()
                require(stop.is_set(), "Unarmed pending action")
                deadline = time.monotonic() + 4
                return original(
                    process, page, label, arm, execute, deadline, window, **kwargs
                )
            # Let the controller finish its initial observation, then interrupt
            # during the final recapture, before the real host commit check.
            screenshot = page.screenshot
            captures = 0

            def recapture(**options):
                nonlocal captures, reached
                frame = screenshot(**options)
                captures += 1
                if captures == 2:
                    reached = True
                    checkpoint()
                return frame

            with patch.object(page, "screenshot", recapture):
                return original(
                    process, page, label, arm, execute, deadline, window, **kwargs
                )
        return original(process, page, label, arm, execute, deadline, window, **kwargs)

    with patch.object(goals, "run_glide", gate):
        rows = execute_plan(
            ACTIONS[:1] if approve else ACTIONS,
            warm_ocr=args.tessdata,
            edge=args.edge,
            stop=stop,
            output_dir=None,
        )
    require(reached, "Did not reach the final capture")
    require(len(rows) == 1, "Unexpected number of dispatched actions")
    row = rows[0]
    clicks = [c["target"] for c in row["after"]["clicks"]]
    if approve:
        require(
            row["verified"] and clicks == ["launch-notes", "note-coral", "pin-note"],
            "Freshly approved run did not complete",
        )
    else:
        require(stop.is_set() and row["errors"] == ["stopped"], "Stop did not latch")
        require(clicks == ["launch-notes", "note-coral"], "Late click reached the app")
        require(row["before"]["notes"] == row["after"]["notes"], "Pin changed")
        require(row["before"]["files"] == row["after"]["files"], "Archive changed")
        require(row["steps"][-1]["outcome"] != "delivered", "Unexpected delivery")
    return {
        "clicks": clicks,
        "final_outcome": row["steps"][-1]["outcome"],
        "subsequent_actions": len(rows) - 1,
    }


def automated(args):
    report = {
        "platform": platform.system(),
        "source": "synthetic activity timestamps",
        "native_reader_available": False,
    }
    if platform.system() == "Windows":
        require(type(windows_reader()()) is int, "No Windows activity reading")
        report["native_reader_available"] = True
    tick = [100]
    stop = TakeoverStop(lambda: tick[0])

    def checkpoint():
        tick[0] += 1
        require(stop.wait(1), "Independent listener missed activity")
        tick[0] -= 1
        time.sleep(0.04)
        require(stop.is_set() and stop.reason == "input", "Input did not stay latched")

    try:
        report["interrupted"] = trial(args, stop, checkpoint)
        require(
            execute_plan(
                ACTIONS,
                warm_ocr=args.tessdata,
                edge=args.edge,
                stop=stop,
                output_dir=None,
            )
            == [],
            "Old run could resume",
        )
        report["stale_denied"] = True
    finally:
        stop.close()
    fresh = TakeoverStop(lambda: tick[0])
    try:
        report["fresh_review"] = trial(args, fresh, lambda: None, approve=True)
    finally:
        fresh.close()
    report["verified"] = True
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--pointer-only", action="store_true")
    parser.add_argument("--tessdata", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true")
    group.add_argument("--attended", action="store_true")
    args = parser.parse_args()
    if args.pointer_only and not args.attended:
        parser.error("--pointer-only requires --attended")
    if args.attended:
        from takeover_room import run

        report = run(args, trial)
    else:
        report = automated(args)
    print(json.dumps(report, indent=2))
