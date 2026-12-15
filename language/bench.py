"""Evaluate a frozen planner on independently written prompts. No input authority."""

import argparse
import hashlib
import json
import platform
import time
from pathlib import Path

from planner import MODEL_SHA, LocalModel, decide

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--input", type=Path, default=ROOT / "eval/heldout.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a fresh output")
    started = time.monotonic()
    model = LocalModel(args.model)
    source = args.input.read_bytes()
    # The model sees the instruction only. Labels are used for scoring downstream.
    prompts = [(x["id"], x["instruction"]) for x in json.loads(source)]
    report = {
        "platform": platform.system(),
        "model_sha256": MODEL_SHA,
        "planner_sha256": hashlib.sha256(
            (ROOT / "language/planner.py").read_bytes()
        ).hexdigest(),
        "parser_sha256": {
            name: hashlib.sha256((ROOT / "language" / name).read_bytes()).hexdigest()
            for name in ("chart_phrases.py", "heading_phrases.py")
        },
        "inputs_sha256": hashlib.sha256(source).hexdigest(),
        "load_ms": round((time.monotonic() - started) * 1000, 2),
        "cases": [],
    }
    for key, instruction in prompts:
        now = time.monotonic()
        answer = decide(instruction, model)
        row = {
            "id": key,
            "instruction": instruction,
            **answer,
            "planning_ms": round((time.monotonic() - now) * 1000, 2),
            "results": [],
        }
        report["cases"].append(row)
        print(key, row["planning_ms"], len(answer["actions"]), flush=True)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")


if __name__ == "__main__":
    main()
