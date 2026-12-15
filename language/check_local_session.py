"""Paired local planner timing and lifecycle checks. No execution authority."""

import argparse
import json
import platform
import statistics
import threading
import time
from pathlib import Path

from local_session import LocalSession
from runtime_host import propose

TASKS = (
    ("Pin Coral.", [{"verb": "pin", "target": "coral"}]),
    ("Archive Atlas.", [{"verb": "archive", "target": "atlas"}]),
    ("Download Lemon.", [{"verb": "download", "target": "lemon"}]),
    (
        "Pin Fern, then archive Cedar.",
        [{"verb": "pin", "target": "fern"}, {"verb": "archive", "target": "cedar"}],
    ),
    (
        "Create a document containing “Snow day.”",
        [{"verb": "write", "text": "Snow day."}],
    ),
    (
        "Make a spreadsheet with Pens 7 and Ink 2.",
        [{"verb": "sheet", "items": [["Pens", 7], ["Ink", 2]]}],
    ),
)


def run(python, model):
    session = LocalSession(python, model)
    trials = []
    stop = threading.Event()
    worker = None
    try:
        for i, (text, expected) in enumerate(TASKS):
            row = {"case": i + 1}
            for mode in ("session", "cold") if i % 2 == 0 else ("cold", "session"):
                start = time.perf_counter()
                proposal = (
                    session.request(text, stop)
                    if mode == "session"
                    else propose(text, model, python, stop)
                )
                row[mode] = round((time.perf_counter() - start) * 1000)
                if proposal != {"actions": expected, "clarify": None}:
                    raise AssertionError((i, mode, proposal))
            if worker is not None and worker is not session._child:
                raise AssertionError("Local model did not stay resident")
            worker = session._child
            trials.append(row)
        cancel = threading.Event()
        timer = threading.Timer(0.05, cancel.set)
        timer.start()
        try:
            session.request(TASKS[3][0], cancel)
        except InterruptedError:
            if worker.poll() is None:
                raise AssertionError("Stopped worker still running")
        else:
            raise AssertionError("Expected Stop during planning")
        finally:
            timer.cancel()
        session.idle_seconds = 0.25
        result = session.request(TASKS[0][0], stop)
        if result["actions"] != TASKS[0][1]:
            raise AssertionError("Unexpected result after restart")
        child = session._child
        child.wait(timeout=5)
        if child is worker or session._child is not None:
            raise AssertionError("Restart/idle expiry failed")
    finally:
        session.close()
    return {
        "platform": platform.system(),
        "unit": "ms",
        "rows": trials,
        "median_after_first": {
            k: statistics.median(r[k] for r in trials[1:]) for k in ("session", "cold")
        },
        "cancel_reaped": True,
        "restart_verified": True,
        "idle_expiry": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.planner_python, args.model), indent=2))
