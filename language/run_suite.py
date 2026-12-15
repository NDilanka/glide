"""Execute only exact benchmark matches in temporary app instances."""

import argparse
import hashlib
import json
import platform
import threading
import time
from pathlib import Path

from runtime_host import ROOT, execute_plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plans", type=Path, required=True)
    parser.add_argument("--input", type=Path, default=ROOT / "eval/heldout.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--execute", required=True, action="store_true")
    parser.add_argument("--warm-ocr", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new report")
    plans = json.loads(args.plans.read_bytes())
    source = args.input.read_bytes()
    labels = json.loads(source)
    if (
        plans["inputs_sha256"] != hashlib.sha256(source).hexdigest()
        or plans["platform"] != platform.system()
        or len(plans["cases"]) != len(labels)
    ):
        parser.error("Mismatched dataset or machine")
    if (
        plans["planner_sha256"]
        != hashlib.sha256((ROOT / "language/planner.py").read_bytes()).hexdigest()
    ):
        parser.error("Planner changed since evaluation")
    for name in ("chart_phrases.py", "heading_phrases.py"):
        if plans.get("parser_sha256", {}).get(name) != hashlib.sha256(
            (ROOT / "language" / name).read_bytes()
        ).hexdigest():
            parser.error("Language parser changed since evaluation")
    plans["browser"] = "Edge" if args.edge else "Chromium"
    plans["office"] = (
        "Microsoft Word + WSL LibreOffice Calc"
        if platform.system() == "Windows"
        else "LibreOffice"
    )
    for idx, (row, case) in enumerate(zip(plans["cases"], labels, strict=True)):
        if (
            row["id"] != case["id"]
            or row["instruction"] != case["instruction"]
            or row["results"]
        ):
            parser.error("Mismatched case or already executed")
        actions = row["actions"]
        if not actions or actions != case["expected"] or row["clarify"] is not None:
            print(case["id"], "withheld", flush=True)
            continue
        now = time.monotonic()
        try:
            row["results"] = execute_plan(
                actions,
                warm_ocr=args.warm_ocr,
                edge=args.edge,
                stop=threading.Event(),
                output_dir=None,
                seed=idx % 2,
            )
        except (RuntimeError, OSError, ValueError) as exc:
            row["results"] = [{"errors": [type(exc).__name__]}]
        row["execution_ms"] = round((time.monotonic() - now) * 1000, 2)
        print(
            case["id"],
            row["execution_ms"],
            [r["errors"] for r in row["results"]],
            flush=True,
        )
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(plans, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
