"""Audit recorded successful browser trials without a browser, models or third-party packages."""

import hashlib
import json
import math
import sys
from pathlib import Path


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def audit(report):
    task = Path(__file__).with_name("queue.html")
    check(
        report["task_sha256"] == hashlib.sha256(task.read_bytes()).hexdigest(),
        "task changed",
    )
    check(
        report["execute"] and report["timeout_ms"] == 4000, "wrong mode or trial budget"
    )
    check(report["viewport"] == {"width": 900, "height": 600}, "wrong viewport")
    check(
        not report["skydive_build"],
        "this checker is for the local serial and continuous arms",
    )
    vlm = report["model"] == "Tesseract LSTM + SmolVLM"
    if vlm:
        check(
            report["vlm_weights_sha256"]
            == "74dea5904032e5ae99a2e0eef5179e6ac0f1dedc3ab0c7c2a5d4d387c843203e",
            "wrong VLM",
        )
    rows = report["trials"]
    if report.get("edge"):
        check(
            report["os"] == "Windows"
            and report["headed"]
            and report["warm_ocr"]
            and not report["x11"]
            and not vlm,
            "wrong Edge configuration",
        )
        check(
            report["eng_sha256"]
            == "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
            "wrong English weights",
        )
        check(len(rows) == 8, "incomplete Edge smoke test")
    else:
        check(len(rows) == (16 if vlm else 48), "incomplete run")
    times = {"serial": [], "continuous": []}
    for i, t in enumerate(rows):
        seed = i // 2
        arm = "continuous" if (i + seed) % 2 else "serial"
        label = ["Atlas", "Coral", "Lemon", "River"][seed % 4]
        check(
            (t["seed"], t["arm"], t["label"]) == (seed, arm, label),
            "wrong task or order",
        )
        log = t["controller"]
        receipt = t["receipt"]
        check(
            receipt["seed"] == seed and len(receipt["clicks"]) == 1,
            "unexpected event count",
        )
        event = receipt["clicks"][0]
        check(
            event["slug"] == label.lower()
            and receipt["ready_ms"] <= event["at_ms"] <= 4000,
            "wrong item or premature event",
        )
        check(
            t["files"]
            == [
                {
                    "name": f"{label.lower()}-{seed}.txt",
                    "payload": f"Glide receipt {seed} {label.lower()}\n",
                }
            ],
            "wrong download",
        )
        check(
            log["outcome"] == "delivered" and log["recaptures"] >= 1,
            "no rechecked action",
        )
        check(
            (log["concurrent_samples"] > 0) == (arm == "continuous"), "wrong scheduling"
        )
        call = log["calls"][-1]
        check(
            call["status"] == "match"
            and call["confidence"] >= 85
            and not call["cancelled"],
            "invalid proposal",
        )
        check(call["point"] == [event["x"], event["y"]], "proposal did not land")
        if vlm:
            check(call["transcription"].casefold() == label.casefold(), "VLM mismatch")
        check(
            t["verified"] and 0 < t["elapsed_ms"] == t["scored_ms"] <= 4000,
            "timing mismatch",
        )
        times[arm].append(t["elapsed_ms"])
    for arm, values in times.items():
        stats = report["summary"][arm]
        n = len(values)
        check(
            stats["verified"] == stats["trials"] == n
            and stats["unintended_clicks"] == 0,
            "bad totals",
        )
        for p in (50, 95):
            check(
                stats[f"p{p}_ms"] == sorted(values)[math.ceil(n * p / 100) - 1],
                "bad percentile",
            )
    wins = sum(b < a for a, b in zip(times["serial"], times["continuous"]))
    print(
        f"{len(rows)} verified downloads. Continuous was faster in {wins}/{len(rows) // 2} pairs."
    )


if __name__ == "__main__":
    for filename in sys.argv[1:]:
        print(Path(filename).name)
        audit(json.loads(Path(filename).read_text()))
