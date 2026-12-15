"""Summarize spatial error and latency from recorded moving-target receipts."""

import argparse
import json
import math
import statistics
from pathlib import Path


def stats(values):
    if not values:
        return None
    values = sorted(values)
    return {"count": len(values), "median": round(statistics.median(values), 2),
            "p95": round(values[math.ceil(.95 * len(values)) - 1], 2), "max": round(values[-1], 2)}


def analyze(report):
    modes = {}
    for mode in sorted({row["mode"] for row in report["rows"]}):
        moving = [r for r in report["rows"] if r["mode"] == mode and r["scenario"] == "moving"]
        distances, elapsed = [], []
        for row in moving:
            for event in row["pointer_events"]:
                if not event["trusted"] or not event["target"]["visible"]:
                    raise ValueError("Cannot score an untrusted pointer or invisible target.")
                target = event["target"]
                distances.append(math.hypot(event["x"] - target["x"], event["y"] - target["y"]))
                elapsed.append(event["ageMs"])
        modes[mode] = {"trials": len(moving), "delivered": len(distances),
                       "hits": sum(r["outcome"] == "hit" for r in moving),
                       "center_error_px": stats(distances), "start_to_pointerdown_ms": stats(elapsed)}
    return modes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(json.loads(args.report.read_text(encoding="utf-8-sig"))), indent=2))
