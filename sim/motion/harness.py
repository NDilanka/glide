"""Measure pixel-only targeting in a disposable offline Playwright page."""

import argparse
import asyncio
import io
import json
import math
import platform
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops
from playwright.async_api import async_playwright

HTML = Path(__file__).with_name("fixture.html").read_text(encoding="utf-8")
PALETTE = {"coral": (234, 82, 109), "mint": (51, 203, 157), "amber": (245, 180, 61)}
VIEWPORT = {"width": 720, "height": 440}
FIELD = (44, 54, 676, 398)


@dataclass(frozen=True)
class Frame:
    center: tuple[int, int] | None
    observed: float


def locate(image, color):
    """Accept one solid marker inside the permitted field."""
    if image.size != (VIEWPORT["width"], VIEWPORT["height"]):
        return None
    cropped = image.crop(FIELD).convert("RGB")
    masks = [
        channel.point([255 if index == value else 0 for index in range(256)])
        for channel, value in zip(cropped.split(), color, strict=True)
    ]
    mask = ImageChops.multiply(ImageChops.multiply(masks[0], masks[1]), masks[2])
    box = mask.getbbox()
    if box is None:
        return None
    left, top, right, bottom = box
    if not (29 <= right - left <= 34 and 29 <= bottom - top <= 34):
        return None
    if mask.histogram()[255] < 670:
        return None
    return FIELD[0] + (left + right) // 2, FIELD[1] + (top + bottom) // 2


async def observe(page, target):
    start = time.monotonic()
    payload = await page.screenshot(timeout=3000, scale="css")
    arrived = time.monotonic()
    with Image.open(io.BytesIO(payload), formats=["PNG"]) as image:
        center = locate(image, PALETTE[target])
    return Frame(center, (start + arrived) / 2)


async def stop_after(stop, delay):
    await asyncio.sleep(delay)
    stop.set()


def score(receipt, clicked, scenario, attempts):
    """Use trusted pointer receipts and rendered target state, never tracker guesses."""
    events = receipt["events"]
    errors = []
    if attempts or len(events) != int(clicked):
        errors.append("unexpected input or network request")
    if scenario != "moving" and events:
        errors.append("input reached a cancelled or disappearing trial")
    if scenario == "disappear" and receipt["rendered"]["visible"]:
        errors.append("fixture did not render target disappearance")
    if not events:
        outcome = {"cancel": "cancelled", "disappear": "disappeared"}.get(
            scenario, "miss"
        )
        return outcome, None, errors
    event = events[0]
    target = event["target"]
    recomputed = (
        event["trusted"]
        and target["visible"]
        and math.hypot(event["x"] - target["x"], event["y"] - target["y"])
        <= receipt["radius"]
    )
    left, top, right, bottom = FIELD
    if not event["trusted"] or not (
        left <= event["x"] < right and top <= event["y"] < bottom
    ):
        errors.append("untrusted or out-of-field input")
    if event["hit"] != recomputed:
        errors.append("fixture and independent pointer scoring disagree")
    return ("hit" if recomputed else "miss"), event["ageMs"], errors


async def run_trial(browser, args, mode, scenario, speed, target, seed):
    async with await browser.new_context(
        viewport=VIEWPORT, device_scale_factor=1, offline=True, service_workers="block"
    ) as context:
        attempts = []

        async def block(route):
            attempts.append(route.request.resource_type)
            await route.abort()

        await context.route("**/*", block)
        page = await context.new_page()
        await page.set_content(HTML)
        await page.evaluate(
            "config => window.motion.start(config)",
            {
                "target": target,
                "speed": speed,
                "seed": seed,
                "disappear": args.decision_ms / 2 if scenario == "disappear" else None,
            },
        )
        stop = asyncio.Event()
        done = asyncio.Event()
        timer = (
            asyncio.create_task(stop_after(stop, args.decision_ms / 2500))
            if scenario == "cancel"
            else None
        )
        sample_count = 0
        latest = None

        async def capture():
            nonlocal latest, sample_count
            latest = await observe(page, target)
            sample_count += 1
            return latest

        async def track():
            while not done.is_set() and not stop.is_set():
                await capture()
                try:
                    await asyncio.wait_for(done.wait(), args.sample_ms / 1000)
                except TimeoutError:
                    pass

        tracking = None
        clicked = False
        age = None
        try:
            first = await capture()
            if mode == "paced":
                tracking = asyncio.create_task(track())
            try:
                await asyncio.wait_for(stop.wait(), args.decision_ms / 1000)
            except TimeoutError:
                pass
            done.set()
            if tracking is not None:
                await tracking
            if not stop.is_set():
                confirmed = await capture()
                aim = confirmed if mode == "paced" else first
                if (
                    confirmed.center
                    and aim.center
                    and page.url == "about:blank"
                    and not stop.is_set()
                ):
                    age = (time.monotonic() - aim.observed) * 1000
                    await page.mouse.click(*aim.center)
                    clicked = True
            if scenario == "cancel" and not stop.is_set():
                raise RuntimeError("Cancellation trial did not receive Stop")
            receipt = await page.evaluate("window.motion.finish()")
        finally:
            done.set()
            if tracking is not None:
                await tracking
            if timer is not None:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)

        outcome, latency, errors = score(receipt, clicked, scenario, attempts)
        return {
            "mode": mode,
            "scenario": scenario,
            "speed_px_s": speed,
            "target": target,
            "seed": seed,
            "outcome": outcome,
            "latency_ms": latency,
            "aim_age_ms": age,
            "samples": sample_count,
            "pointer_events": receipt["events"],
            "network_attempts": len(attempts),
            "errors": errors,
        }


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "min": round(ordered[0], 2),
        "p50": round(statistics.median(ordered), 2),
        "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
        "max": round(ordered[-1], 2),
    }


def summarize(rows):
    output = {}
    for mode in ("paced", "serial"):
        selected = [row for row in rows if row["mode"] == mode]
        outcome = {
            key: sum(row["outcome"] == key for row in selected)
            for key in ("hit", "miss", "cancelled", "disappeared")
        }
        outcome["hit_latency_ms"] = distribution(
            [row["latency_ms"] for row in selected if row["outcome"] == "hit"]
        )
        outcome["aim_age_ms"] = distribution(
            [row["aim_age_ms"] for row in selected if row["aim_age_ms"] is not None]
        )
        output[mode] = outcome
    return output


async def run(args):
    rows = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="msedge" if args.edge else None
        )
        try:
            version = browser.version
            for speed in args.speeds:
                for target in args.targets:
                    for seed in range(1, args.repeats + 1):
                        modes = ("serial", "paced") if seed % 2 else ("paced", "serial")
                        for mode in modes:
                            rows.append(
                                await run_trial(
                                    browser, args, mode, "moving", speed, target, seed
                                )
                            )
            for scenario in ("cancel", "disappear"):
                for mode in ("paced", "serial"):
                    rows.append(
                        await run_trial(
                            browser,
                            args,
                            mode,
                            scenario,
                            args.speeds[-1],
                            args.targets[0],
                            1,
                        )
                    )
        finally:
            await browser.close()
    return {
        "platform": platform.system(),
        "browser": "Edge" if args.edge else "Chromium",
        "browser_version": version,
        "decision_delay_ms": args.decision_ms,
        "sample_delay_ms": args.sample_ms,
        "speeds_px_s": args.speeds,
        "targets": args.targets,
        "repeats": args.repeats,
        "summary": summarize(rows),
        "rows": rows,
        "passed": all(not row["errors"] for row in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--speeds", nargs="+", type=int, default=[90, 240, 420])
    parser.add_argument(
        "--targets", nargs="+", choices=PALETTE, default=["coral", "mint"]
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--decision-ms", type=int, default=120)
    parser.add_argument("--sample-ms", type=int, default=15)
    args = parser.parse_args()
    if not (
        len(args.speeds) <= 8
        and all(0 < speed <= 1200 for speed in args.speeds)
        and 1 <= args.repeats <= 30
        and 30 <= args.decision_ms <= 1000
        and 5 <= args.sample_ms <= 100
        and len(args.targets) <= len(PALETTE)
    ):
        parser.error(
            "Choose 1–8 speeds of 1–1200 pixels/s, 1–30 repeats and bounded trial delays."
        )
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose a new report filename.")
    report = asyncio.run(run(args))
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    print(json.dumps(report["summary"], indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
