"""Run the Rust controller on pixels from one offline Chromium page."""

import argparse
import hashlib
import io
import json
import math
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
TASK = HERE / "queue.html"
LABELS = ("Atlas", "Coral", "Lemon", "River")
SIZE = {"width": 900, "height": 600}
LIMIT = 4000


def read(process, timeout=25):
    try:
        line = process.responses.get(timeout=timeout)
    except queue.Empty as error:
        raise TimeoutError("controller unresponsive") from error
    if not line:
        raise RuntimeError("controller stopped")
    return json.loads(line)


@contextmanager
def controller(args):
    controller_name = "browser_loop.exe" if sys.platform == "win32" else "browser_loop"
    command = [
        HERE.parent / "target/release/examples" / controller_name,
        sys.executable,
        "-I",
        HERE / "ground.py",
    ]
    if args.vlm:
        python, model_dir = args.vlm
        command.extend(
            [python, "-I", HERE.parent / "vlm/worker.py", "--model-dir", model_dir]
        )
    env = os.environ.copy()
    if args.warm_ocr:
        env["GLIDE_TESSDATA"] = str(args.warm_ocr.resolve())
    else:
        env.pop("GLIDE_TESSDATA", None)
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env
    )
    process.responses = queue.Queue()

    def receive():
        for line in process.stdout:
            process.responses.put(line)
        process.responses.put(b"")

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        if read(process, 150) != {"op": "ready"}:
            raise RuntimeError("model unavailable")
        yield process
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        reader.join(timeout=2)
        process.stdout.close()


def run_glide(process, page, label, arm, execute, deadline, window, *, stop=None):
    if arm not in ("continuous", "serial", "paced"):
        raise ValueError("unsupported sampling policy")
    capture_time = 0
    config = {
        "instruction": label,
        "continuous": arm != "serial",
        "sample_wait_ms": 125 if arm == "paced" else 0,
        "execute": execute,
    }
    process.stdin.write(json.dumps(config).encode() + b"\n")
    process.stdin.flush()
    recaptures = clicks = 0
    next_sample = 0.0
    while True:
        event = read(process)
        op = event["op"]
        if op in ("capture", "recapture"):
            before = time.perf_counter_ns()
            recaptures += int(op == "recapture")
            if window:
                if op == "capture":
                    # Keep repeated X11 reads bounded while the worker is busy.
                    time.sleep(max(0.0, next_sample - time.monotonic()))
                    next_sample = time.monotonic() + 1 / 30
                process.stdin.write(window.pixels())
                process.stdin.flush()
                capture_time += time.perf_counter_ns() - before
                continue
            png = page.screenshot(timeout=3000)
            with Image.open(io.BytesIO(png)) as im:
                if im.size != (900, 600):
                    raise ValueError("unexpected browser scale")
                process.stdin.write(im.convert("RGB").tobytes())
            capture_time += time.perf_counter_ns() - before
        elif op == "click":
            if not execute or clicks or not recaptures:
                raise RuntimeError("unauthorized delivery")
            x, y = event["x"], event["y"]
            if not (0 <= x < 900 and 0 <= y < 600):
                raise ValueError("invalid pixel")
            # This is the host commit boundary. A stopped operation gets a
            # distinct acknowledgement and the host never submits the click.
            stopped = stop is not None and stop.is_set()
            allowed = not stopped and time.monotonic() < deadline
            if allowed:
                (window or page.mouse).click(x, y)
                clicks += 1
            process.stdin.write(bytes([2 if stopped else int(allowed)]))
        elif op == "result":
            return dict(event, recaptures=recaptures, capture_us=capture_time // 1000)
        else:
            raise ValueError("invalid controller operation")
        process.stdin.flush()


def verify(seed, label, receipt, files, preview=False):
    slug = label.lower()
    clicks = receipt["clicks"]
    if preview:
        return not clicks and not files
    expected = [
        {"name": f"{slug}-{seed}.txt", "payload": f"Glide receipt {seed} {slug}\n"}
    ]
    return (
        receipt["seed"] == seed
        and files == expected
        and len(clicks) == 1
        and clicks[0]["slug"] == slug
        and receipt["ready_ms"] is not None
        and 0 <= clicks[0]["at_ms"] - receipt["ready_ms"] <= LIMIT
    )


def trial(browser, process, seed, arm, args):
    label = LABELS[seed % 4]
    dimensions = (
        {"no_viewport": True}
        if args.x11
        else {"viewport": SIZE, "device_scale_factor": 1}
    )
    window = None
    context = browser.new_context(
        **dimensions, offline=True, accept_downloads=True, service_workers="block"
    )
    try:
        page = context.new_page()
        if args.x11:
            from private_x11 import PrivateWindow

            window = PrivateWindow(browser, page)
        downloads = []
        page.on("download", downloads.append)
        if arm == "skydive":
            print(
                f"Ask Skydive to wait for the queue and download {label} once.",
                file=sys.stderr,
            )
            input("Press Enter here when the task is armed. ")
            page.bring_to_front()
        start = time.monotonic()
        page.goto(f"{TASK.as_uri()}?seed={seed}", wait_until="load")
        if arm == "skydive":
            while not downloads and time.monotonic() < start + LIMIT / 1000:
                page.wait_for_timeout(20)
            result = {}
        else:
            result = run_glide(
                process, page, label, arm, args.execute, start + LIMIT / 1000, window
            )
        # The application is first queried for truth *after* the controller stops.
        if result.get("outcome") == "delivered":
            end = time.monotonic() + 0.5
            while not downloads and time.monotonic() < end:
                page.wait_for_timeout(10)
        files = []
        with tempfile.TemporaryDirectory() as tmp:
            for index, item in enumerate(downloads):
                path = Path(tmp) / str(index)
                item.save_as(path)
                files.append(
                    {
                        "name": item.suggested_filename,
                        "payload": path.read_bytes().decode("utf-8"),
                    }
                )
            receipt = page.evaluate("window.receipt()")
            correct = verify(seed, label, receipt, files, not args.execute)
            elapsed = (time.monotonic() - start) * 1000
        outcome = result.get("outcome")
        if arm != "skydive":
            correct &= outcome == ("delivered" if args.execute else "preview")
        success = correct and elapsed <= LIMIT
        if arm == "skydive":
            input("Stop Skydive before continuing. Press Enter when stopped. ")
        return {
            "seed": seed,
            "arm": arm,
            "label": label,
            "controller": result,
            "receipt": receipt,
            "files": files,
            "verified": success,
            "elapsed_ms": round(elapsed, 3),
            "scored_ms": round(elapsed, 3) if success else LIMIT,
        }
    finally:
        if window:
            window.close()
        context.close()


def summarize(trials):
    out = {}
    for arm in sorted({t["arm"] for t in trials}):
        rows = [t for t in trials if t["arm"] == arm]
        times = sorted(t["scored_ms"] for t in rows)
        calls = [c for t in rows for c in t["controller"].get("calls", [])]
        stray = 0
        for t in rows:
            clicks = t["receipt"]["clicks"]
            stray += len(clicks) - int(
                any(c["slug"] == t["label"].lower() for c in clicks)
            )
        out[arm] = {
            "trials": len(rows),
            "verified": sum(t["verified"] for t in rows),
            "unintended_clicks": stray,
            "p50_ms": times[math.ceil(len(rows) * 0.50) - 1],
            "p95_ms": times[math.ceil(len(rows) * 0.95) - 1],
            "model_calls": len(calls),
            "overlapping_samples": sum(
                t["controller"].get("concurrent_samples", 0) for t in rows
            ),
        }
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", help="allow one click per disposable page"
    )
    parser.add_argument("--vlm", nargs=2, metavar=("PYTHON", "MODEL_DIR"))
    parser.add_argument("--count", type=int, choices=range(1, 25), default=24)
    parser.add_argument(
        "--x11", action="store_true", help="use only sibling Xvfb for input and capture"
    )
    parser.add_argument(
        "--edge",
        action="store_true",
        help="use an installed Microsoft Edge in a fresh context",
    )
    parser.add_argument(
        "--warm-ocr",
        type=Path,
        metavar="TESSDATA",
        help="keep the local LSTM loaded via tesserocr",
    )
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--skydive-build", help="operator-assisted comparison on a Mac with Skydive"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.x11:
        args.headed = True
        if not os.environ.get("GLIDE_XVFB_PID"):
            parser.error("use browser/isolated.py for private X11")
        if platform.system() != "Linux":
            parser.error("X11 mode requires isolated.py on Linux")
    if args.skydive_build and (
        platform.system() != "Darwin" or not args.execute or not args.headed
    ):
        parser.error("the Skydive comparison requires --headed --execute on a Mac")
    if args.output.exists():
        parser.error("choose a new results file")
    ocr_hash = None
    if args.warm_ocr:
        import tesserocr

        version = tesserocr.tesseract_version().splitlines()[0]
        ocr_hash = hashlib.sha256(
            (args.warm_ocr / "eng.traineddata").read_bytes()
        ).hexdigest()
    else:
        version = subprocess.check_output(
            ["tesseract", "--version"], text=True
        ).splitlines()[0]
    weights = None
    if args.vlm:
        with (Path(args.vlm[1]) / "model.safetensors").open("rb") as model:
            weights = hashlib.file_digest(model, "sha256").hexdigest()
    trials = []
    with sync_playwright() as playwright, controller(args) as process:
        flags = ["--disable-gpu"]
        if args.x11:
            flags += ["--force-device-scale-factor=1", "--window-size=900,687"]
        browser = playwright.chromium.launch(
            headless=not args.headed,
            args=flags,
            channel="msedge" if args.edge else None,
        )
        report = {
            "model": "Tesseract LSTM" + (" + SmolVLM" if args.vlm else ""),
            "os": platform.system(),
            "arch": platform.machine(),
            "browser": browser.version,
            "task_sha256": hashlib.sha256(TASK.read_bytes()).hexdigest(),
            "viewport": SIZE,
            "headed": args.headed,
            "execute": args.execute,
            "x11": args.x11,
            "vlm_weights_sha256": weights,
            "tesseract": version,
            "eng_sha256": ocr_hash,
            "warm_ocr": bool(args.warm_ocr),
            "edge": args.edge,
            "skydive_build": args.skydive_build,
            "timeout_ms": LIMIT,
            "trials": trials,
        }
        for seed in range(args.count):
            arms = ["skydive" if args.skydive_build else "serial", "continuous"]
            if seed % 2:
                arms.reverse()
            for arm in arms:
                row = trial(browser, process, seed, arm, args)
                trials.append(row)
                print(
                    seed,
                    arm,
                    row["label"],
                    row["verified"],
                    row["elapsed_ms"],
                    flush=True,
                )
        browser.close()
    report["summary"] = summarize(trials)
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(json.dumps(report["summary"], indent=2))
    return int(not all(t["verified"] for t in trials))


if __name__ == "__main__":
    raise SystemExit(main())
