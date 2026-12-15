"""End-to-end desktop scenarios using Glide's pixel-only Rust controller."""

import argparse
import base64
import copy
import hashlib
import io
import json
import math
import platform
import sys
import tempfile
import time
from pathlib import Path

import tesserocr
from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "browser"))
from run import SIZE, controller, run_glide

TASK = HERE / "desktop.html"
# The controller gets one word at a time. The expected events below belong to
# the scorer. The actor gets neither element IDs nor application state.
TASKS = {
    "files": ("Files", "Reports", "Atlas", "Archive"),
    "notes": ("Notes", "Coral", "Pin"),
    "browser": ("Browser", "Lemon", "Save"),
}
EVENTS = {
    "files": ["launch-files", "folder-reports", "file-atlas", "archive-file"],
    "notes": ["launch-notes", "note-coral", "pin-note"],
    "browser": ["launch-browser", "page-lemon", "save-download"],
}
ARMS = ("standard", "serial", "continuous", "paced")


class FastCapture:
    """A page-scoped lossless screenshot source, with no element lookup."""

    def __init__(self, page):
        self.session = page.context.new_cdp_session(page)
        self.mouse = page.mouse

    def screenshot(self, *, timeout):
        reply = self.session.send(
            "Page.captureScreenshot",
            {"format": "png", "optimizeForSpeed": True},
            timeout=timeout,
        )
        return base64.b64decode(reply["data"], validate=True)


def pixel_digest(png):
    with Image.open(io.BytesIO(png)) as image:
        return hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()


def verify(task, before, after, downloads, steps):
    problems = []
    wanted = copy.deepcopy(before)
    if task == "files":
        (atlas,) = [f for f in wanted["files"] if f["id"] == "atlas"]
        if atlas["folder"] != "reports":
            raise ValueError("unexpected initial folder")
        atlas["folder"] = "archive"
    elif task == "notes":
        (coral,) = [n for n in wanted["notes"] if n["id"] == "coral"]
        if coral["pinned"]:
            raise ValueError("unexpected initial pin")
        coral["pinned"] = True
    elif task == "browser":
        wanted["downloads"] = [{"filename": "lemon.txt", "content": "Lemon report\n"}]
    else:
        raise ValueError("unknown task")
    wanted["windows"][task]["open"] = True
    if wanted["windows"] != after["windows"]:
        problems.append("windows")
    for key in ("files", "notes"):

        def by_id(items):
            return sorted(items, key=lambda item: item["id"])

        if by_id(after[key]) != by_id(wanted[key]):
            problems.append(key)
    if after["downloads"] != wanted["downloads"] or downloads != wanted["downloads"]:
        problems.append("downloads")
    if before["clicks"] or [x["target"] for x in after["clicks"]] != EVENTS[task]:
        problems.append("events")
    if after["focus"] != task or after["seed"] != before["seed"]:
        problems.append("scope")
    if len(steps) != len(EVENTS[task]) or len(steps) != len(after["clicks"]):
        problems.append("step_count")
    for step, event in zip(steps, after["clicks"]):
        if (
            step["outcome"] != "delivered"
            or step["recaptures"] < 1
            or event["app"] != task
            or not step["calls"]
            or step["calls"][-1]["status"] != "match"
            or step["calls"][-1]["cancelled"]
            or not 85 <= step["calls"][-1]["confidence"] <= 100
            or step["calls"][-1]["point"] != [event["x"], event["y"]]
        ):
            problems.append("delivery")
    return problems


def trial(browser, worker, args, task, seed, arm, *, viewer=None):
    context = browser.new_context(
        viewport=SIZE,
        device_scale_factor=1,
        offline=True,
        accept_downloads=True,
        service_workers="block",
    )
    try:
        page = context.new_page()
        files, steps = [], []
        page.on("download", files.append)
        page.goto(f"{TASK.as_uri()}?seed={seed}", wait_until="load")
        before = page.evaluate("window.receipt()")
        fast = FastCapture(page)
        initial = pixel_digest(page.screenshot(timeout=3000))
        if initial != pixel_digest(fast.screenshot(timeout=3000)):
            raise RuntimeError("lossless capture calibration failed")
        surface = page if arm == "standard" else fast
        policy = "serial" if arm == "standard" else arm
        start = time.monotonic()
        stop = viewer.stop if viewer is not None else None
        for word in TASKS[task]:
            if viewer is not None:
                viewer.show(page, word, None)
                if stop.wait(viewer.delay):
                    break
            step = run_glide(
                worker,
                surface,
                word,
                policy,
                args.execute,
                time.monotonic() + 4,
                None,
                stop=stop,
            )
            steps.append(step)
            if viewer is not None:
                viewer.show(page, word, step)
                if stop.is_set():
                    break
            if step["outcome"] != "delivered":
                break
        if task == "browser" and steps and steps[-1]["outcome"] == "delivered":
            end = time.monotonic() + 0.75
            while not files and time.monotonic() < end:
                page.wait_for_timeout(10)
        downloads = []
        with tempfile.TemporaryDirectory() as td:
            for i, item in enumerate(files):
                path = Path(td) / str(i)
                item.save_as(path)
                downloads.append(
                    {
                        "filename": item.suggested_filename,
                        "content": path.read_bytes().decode(),
                    }
                )
        after = page.evaluate("window.receipt()")
        if stop is not None and stop.is_set():
            errors = ["stopped"]
        elif args.execute:
            errors = verify(task, before, after, downloads, steps)
        else:
            errors = (
                []
                if before == after
                and not downloads
                and steps[0]["outcome"] == "preview"
                else ["preview"]
            )
        elapsed = round((time.monotonic() - start) * 1000, 3)
        return {
            "initial_pixels": initial,
            "task": task,
            "seed": seed,
            "arm": arm,
            "elapsed_ms": elapsed,
            "before": before,
            "after": after,
            "downloads": downloads,
            "steps": steps,
            "errors": errors,
        }
    finally:
        context.close()


def summary(trials):
    result = {}
    for arm in sorted({t["arm"] for t in trials}):
        rows = [t for t in trials if t["arm"] == arm]
        steps = [step for t in rows for step in t["steps"]]
        times = sorted(
            t["elapsed_ms"] if not t["errors"] else 4000 * len(TASKS[t["task"]])
            for t in rows
        )

        def percentile(p, times=times):
            return times[math.ceil(len(times) * p / 100) - 1]

        strays = sum(
            1
            for t in rows
            for i, e in enumerate(t["after"]["clicks"])
            if i >= len(EVENTS[t["task"]]) or e["target"] != EVENTS[t["task"]][i]
        )
        result[arm] = {
            "trials": len(rows),
            "verified": sum(not r["errors"] for r in rows),
            "delivered": sum(s["outcome"] == "delivered" for s in steps),
            "strays": strays,
            "overlapping_samples": sum(s["concurrent_samples"] for s in steps),
            "frames": sum(s["samples"] + s["recaptures"] for s in steps),
            "p50_ms": percentile(50),
            "p95_ms": percentile(95),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--warm-ocr", required=True, type=Path)
    parser.add_argument("--seeds", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--arms", choices=ARMS, nargs="+", default=list(ARMS))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.vlm = None
    if len(set(args.arms)) != len(args.arms):
        parser.error("choose each arm only once")
    if args.output.exists():
        parser.error("use a new results file")
    trials = []
    with sync_playwright() as pw, controller(args) as worker:
        browser = pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=not args.headed,
            args=["--disable-gpu"],
        )
        for seed in range(args.seeds):
            for j, task in enumerate(TASKS):
                # Rotate order to balance which policy sees a warm page first.
                offset = (seed + j) % len(args.arms)
                for arm in args.arms[offset:] + args.arms[:offset]:
                    result = trial(browser, worker, args, task, seed, arm)
                    trials.append(result)
                    print(
                        seed,
                        task,
                        arm,
                        result["elapsed_ms"],
                        result["errors"],
                        flush=True,
                    )
        report = {
            "os": platform.system(),
            "arms": args.arms,
            "seeds": args.seeds,
            "tesseract": tesserocr.tesseract_version().splitlines()[0],
            "eng_sha256": hashlib.sha256(
                (args.warm_ocr / "eng.traineddata").read_bytes()
            ).hexdigest(),
            "browser": browser.version,
            "edge": args.edge,
            "execute": args.execute,
            "task_sha256": hashlib.sha256(TASK.read_bytes()).hexdigest(),
            "trials": trials,
            "summary": summary(trials),
        }
        browser.close()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    return int(any(t["errors"] for t in trials))


if __name__ == "__main__":
    raise SystemExit(main())
