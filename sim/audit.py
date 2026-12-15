"""Recheck complete desktop experiments without running models or browsers."""

import hashlib
import json
import math
import sys
from pathlib import Path

ARMS = ["standard", "serial", "continuous", "paced"]
EVENTS = {
    "files": ["launch-files", "folder-reports", "file-atlas", "archive-file"],
    "notes": ["launch-notes", "note-coral", "pin-note"],
    "browser": ["launch-browser", "page-lemon", "save-download"],
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_effect(row):
    before, after = row["before"], row["after"]
    task = row["task"]
    require(before["focus"] is None and after["focus"] == task, "focus")
    require(before["seed"] == after["seed"] == row["seed"], "seed")
    require(not before["clicks"] and not before["downloads"], "dirty start")
    require(set(before["windows"]) == set(after["windows"]) == set(EVENTS), "apps")
    for app, window in before["windows"].items():
        require(not window["open"] and not window["minimized"], "initial windows")
        require(after["windows"][app] == dict(window, open=app == task), "other effect")
    for key, obj, field, initial, final in (
        ("files", "atlas", "folder", "reports", "archive"),
        ("notes", "coral", "pinned", False, True),
    ):
        expected = {x["id"]: x.copy() for x in before[key]}
        require(len(expected) == len(before[key]) == len(after[key]), "object count")
        require(expected[obj][field] == initial, "initial object")
        if task == key:
            expected[obj][field] = final
        require(expected == {x["id"]: x for x in after[key]}, "wrong object")
    files = (
        [{"filename": "lemon.txt", "content": "Lemon report\n"}]
        if task == "browser"
        else []
    )
    require(files == after["downloads"] == row["downloads"], "wrong file")
    events = after["clicks"]
    require([e["target"] for e in events] == EVENTS[task], "stray or missing click")
    require(len(row["steps"]) == len(events), "steps")
    last = -1
    for step, event in zip(row["steps"], events):
        require(event["app"] == task and event["t"] > last, "wrong app or order")
        last = event["t"]
        require(step["outcome"] == "delivered" and step["recaptures"] > 0, "delivery")
        require(step["dispatched"] == len(step["calls"]) > 0, "worker records")
        require(
            0 < step["samples"] and 0 < step["capture_us"] <= step["elapsed_us"],
            "timing",
        )
        call = step["calls"][-1]
        require(
            call["status"] == "match" and not call["cancelled"], "invalid inference"
        )
        require(85 <= call["confidence"] <= 100, "OCR confidence")
        require(call["point"] == [event["x"], event["y"]], "coordinates")
        require(0 <= event["x"] < 900 and 0 <= event["y"] < 600, "extent")
    require(not row["errors"] and 0 < row["elapsed_ms"] < math.inf, "failure")


def audit(doc):
    require(
        doc["execute"] and doc["arms"] == ARMS and doc["seeds"] == 4, "incomplete run"
    )
    require(
        doc["task_sha256"]
        == hashlib.sha256(
            Path(__file__).with_name("desktop.html").read_bytes()
        ).hexdigest(),
        "fixture changed",
    )
    require(
        doc["eng_sha256"]
        == "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
        "model changed",
    )
    rows = doc["trials"]
    require(len(rows) == 48, "trial count")
    times = {arm: [] for arm in ARMS}
    for index, row in enumerate(rows):
        seed, j = divmod(index, 12)
        task = list(EVENTS)[j // 4]
        arm = ARMS[(seed + j // 4 + j % 4) % 4]
        require(
            (row["seed"], row["task"], row["arm"]) == (seed, task, arm),
            "unmatched or out of order",
        )
        first = rows[seed * 12]
        require(
            first["initial_pixels"] == row["initial_pixels"]
            and first["before"] == row["before"],
            "unmatched start",
        )
        check_effect(row)
        times[arm].append(row["elapsed_ms"])
    require(set(doc["summary"]) == set(ARMS), "summary arms")
    for arm, durations in times.items():
        steps = [s for row in rows if row["arm"] == arm for s in row["steps"]]
        overlaps = sum(s["concurrent_samples"] for s in steps)
        if arm in ("standard", "serial"):
            require(overlaps == 0, "serial overlap")
        if arm == "continuous":
            require(overlaps > 0, "continuous capture did not overlap")
        expected = {
            "trials": 12,
            "verified": 12,
            "delivered": 40,
            "strays": 0,
            "overlapping_samples": overlaps,
            "frames": sum(s["samples"] + s["recaptures"] for s in steps),
            "p50_ms": sorted(durations)[5],
            "p95_ms": max(durations),
        }
        require(expected == doc["summary"][arm], "summary mismatch")
    return {
        f"{a} faster than {b}": sum(x < y for x, y in zip(times[a], times[b]))
        for a, b in [
            ("serial", "standard"),
            ("paced", "continuous"),
            ("paced", "serial"),
        ]
    }


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit("pass a complete desktop JSON report")
    for path in sys.argv[1:]:
        print(path, audit(json.loads(Path(path).read_text())))
