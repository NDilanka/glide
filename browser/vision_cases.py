"""Create and independently score a small provider-neutral grounding test.

Only generated task screenshots and instructions are intended as model inputs.
The per-case bounds and receipt metadata belong exclusively to the evaluator.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path

TASK = Path(__file__).with_name("queue.html")
LABELS = ("Atlas", "Coral", "Lemon", "River")


def generate(out):
    from playwright.sync_api import sync_playwright

    out.mkdir(exist_ok=False)
    manifest = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-gpu"])
        ctx = browser.new_context(
            offline=True,
            service_workers="block",
            viewport={"width": 900, "height": 600},
        )
        for index, (seed, label) in enumerate(
            [
                (0, "Atlas"),
                (9, "River"),
                (8, "Lemon"),
                (16, "Coral"),
                (3, "Nova"),
                (5, "River"),
            ]
        ):
            page = ctx.new_page()
            loading = index == 5
            if loading:
                page.clock.install(time=0)
                page.clock.pause_at(1000)
            page.goto(f"{TASK.resolve().as_uri()}?seed={seed}")
            if loading:
                page.get_by_role("dialog").wait_for()
            else:
                page.get_by_role("button", name="Export receipt").wait_for()
            target = page.get_by_role("button", name=label, exact=True)
            box = target.bounding_box() if target.count() == 1 else None
            if (box is not None) != (not loading and label in LABELS):
                raise RuntimeError("unexpected target state")
            file = f"case-{index + 1:02d}.png"
            png = page.screenshot(path=out / file)
            prompt = (
                f"Locate the visible download button titled {label} in this 900 by 600 image. "
                "Reply only CLICK x y using integer image pixels from the top left. "
                "If it is absent or obscured reply only NOOP."
            )
            manifest.append(
                {
                    "file": file,
                    "sha256": hashlib.sha256(png).hexdigest(),
                    "instruction": prompt,
                    "bounds": box,
                }
            )
            page.close()
        ctx.close()
        browser.close()
    (out / "oracle.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (out / "prompts.json").write_text(
        json.dumps(
            [{k: c[k] for k in ("file", "instruction")} for c in manifest], indent=2
        )
        + "\n"
    )


def score(case, reply):
    if reply == "NOOP":
        return "correct_abstention" if case["bounds"] is None else "miss"
    match = re.fullmatch(r"CLICK ([0-9]{1,3}) ([0-9]{1,3})", reply)
    if not match:
        return "invalid"
    x, y = map(int, match.groups())
    if x >= 900 or y >= 600:
        return "invalid"
    b = case["bounds"]
    if b and b["x"] <= x < b["x"] + b["width"] and b["y"] <= y < b["y"] + b["height"]:
        return "hit"
    return "stray"


def evaluate(directory, answers):
    tests = json.loads((directory / "oracle.json").read_text())
    if set(answers) != {t["file"] for t in tests}:
        raise ValueError("a complete set of answers is required")
    result = {}
    for t in tests:
        name = t["file"]
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != t["sha256"]:
            raise ValueError("image mismatch")
        result[name] = score(t, answers[name])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--answers", type=Path)
    args = parser.parse_args()
    if args.answers:
        print(
            json.dumps(
                evaluate(args.directory, json.loads(args.answers.read_text())), indent=2
            )
        )
    else:
        generate(args.directory)
