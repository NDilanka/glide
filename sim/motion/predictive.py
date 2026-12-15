"""Compare a bounded pixel-motion predictor with Glide's unchanged baseline controllers."""

import argparse
import asyncio
import io
import json
import math
import platform
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from .harness import FIELD, HTML, PALETTE, VIEWPORT, distribution, locate, run_trial, score

MODES = ("serial", "paced", "predictive")


@dataclass(frozen=True)
class Sample:
    point: tuple | None
    timestamp: float
    crowded: bool = False


def sample_pixels(image, target, timestamp):
    center = locate(image, PALETTE[target])
    if center is None:
        return Sample(None, timestamp)
    x, y = center
    # Even a partially occluded decoy can invalidate prediction.
    patch = image.crop((x - 40, y - 40, x + 41, y + 41)).convert("RGB")
    colors = dict((rgb, count) for count, rgb in patch.getcolors(81 * 81))
    crowded = any(colors.get(rgb, 0) for name, rgb in PALETTE.items() if name != target)
    return Sample(center, timestamp, crowded)


def predict(samples, now):
    """Use observed pixels/times only. Return a point, decision, and lead in pixels."""
    if not samples or samples[-1].point is None:
        return None, "target-unconfirmed", 0.0
    last = samples[-1]
    age = now - last.timestamp
    if not 0 <= age <= 0.080:
        return None, "stale", 0.0
    recent = samples[-3:]
    if any(s.crowded or s.point is None for s in recent):
        return None, "ambiguous-track", 0.0
    if len(recent) < 3:
        return last.point, "insufficient-history", 0.0
    first, middle, last = recent
    dt1, dt2 = middle.timestamp - first.timestamp, last.timestamp - middle.timestamp
    if not (0.008 <= dt1 <= 0.160 and 0.008 <= dt2 <= 0.160):
        return last.point, "uncertain-timing", 0.0
    a, b, c = first.point, middle.point, last.point
    dx, dy = c[0] - a[0], c[1] - a[1]
    duration = dt1 + dt2
    vx, vy = dx / duration, dy / duration
    residual = math.hypot(b[0] - (a[0] + vx * dt1), b[1] - (a[1] + vy * dt1))
    if max(math.dist(a, b) / dt1, math.dist(b, c) / dt2) > 1400:
        return None, "discontinuity", 0.0
    if residual > 3.5 or (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) <= 0:
        return c, "unstable-direction", 0.0
    speed = math.hypot(vx, vy)
    # 6 px is below half of the detector's minimum accepted marker radius.
    # The rounded candidate must also be an exact target pixel in the final image.
    horizon = min(age, 0.025, 6.0 / speed)
    point = round(c[0] + vx * horizon), round(c[1] + vy * horizon)
    lead = math.dist(c, point)
    if not (FIELD[0] <= point[0] < FIELD[2] and FIELD[1] <= point[1] < FIELD[3]) or lead > 6.5:
        return c, "lead-limit", 0.0
    return point, "bounded-lead" if point != c else "fresh-center", lead


async def predictive_trial(browser, args, scenario, speed, target, seed):
    async with await browser.new_context(viewport=VIEWPORT, device_scale_factor=1,
                                         offline=True, service_workers="block") as context:
        requests = []

        async def block(route):
            requests.append(route.request.resource_type)
            await route.abort()

        await context.route("**/*", block)
        page = await context.new_page()
        await page.set_content(HTML)
        await page.evaluate("config => window.motion.start(config)", {
            "target": target, "speed": speed, "seed": seed, "challenge": scenario,
            "disappear": args.decision_ms / 2 if scenario == "disappear" else None,
        })
        stop = asyncio.Event()
        phase = asyncio.Event()
        history = []

        async def cancel():
            await phase.wait()
            stop.set()

        cancel_phase = scenario.removeprefix("stop-") if scenario.startswith("stop-") else None
        timer = asyncio.create_task(cancel()) if cancel_phase else None

        async def checkpoint(name):
            if cancel_phase == name:
                phase.set()
                await asyncio.sleep(0)  # Give the independent Stop task its turn.

        async def capture():
            start = time.monotonic()
            data = await page.screenshot(timeout=3000, scale="css")
            end = time.monotonic()
            with Image.open(io.BytesIO(data), formats=("PNG",)) as png:
                image = png.convert("RGB")
            history.append(sample_pixels(image, target, (start + end) / 2))
            return image, start

        clicked = False
        aim_age = click_ack = final_to_ack = None
        lead = 0.0
        reason = "stopped"
        try:
            await checkpoint("initial")
            if not stop.is_set():
                await capture()
                decision_end = time.monotonic() + max(args.decision_ms, args.user_pace_ms) / 1000
                while not stop.is_set() and time.monotonic() < decision_end:
                    await checkpoint("pace")
                    if not stop.is_set():
                        await capture()
                    remaining = max(0, decision_end - time.monotonic())
                    if remaining and not stop.is_set():
                        try:
                            await asyncio.wait_for(stop.wait(), min(remaining, args.sample_ms / 1000))
                        except TimeoutError:
                            pass
                if not stop.is_set():
                    # Fire the independent confirmation Stop while the screenshot is pending.
                    if cancel_phase == "confirm":
                        phase.set()
                    image, started = await capture()
                    if not stop.is_set():
                        point, reason, lead = predict(history, time.monotonic())
                        if point and image.getpixel(point) != PALETTE[target]:
                            point, reason, lead = None, "outside-confirmed-pixels", 0.0
                        await checkpoint("dispatch")
                        if stop.is_set():
                            reason, lead = "stopped", 0.0
                        elif point and page.url == "about:blank":
                            sent = time.monotonic()
                            aim_age = (sent - history[-1].timestamp) * 1000
                            await page.mouse.click(*point)
                            ack = time.monotonic()
                            clicked = True
                            click_ack = (ack - sent) * 1000
                            final_to_ack = (ack - started) * 1000
            receipt = await page.evaluate("window.motion.finish()")
        finally:
            if timer:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
        outcome, latency, errors = score(receipt, clicked, scenario, requests)
        if cancel_phase:
            if not stop.is_set():
                errors.append("independent Stop checkpoint did not fire")
            if not clicked:
                outcome = "cancelled"
        elif scenario in {"duplicate", "crossing"} and not clicked:
            outcome = "withheld"
            if reason not in {"target-unconfirmed", "ambiguous-track"}:
                errors.append("challenge did not exercise a visible ambiguity")
        return {"mode": "predictive", "scenario": scenario, "speed_px_s": speed, "target": target,
                "seed": seed, "outcome": outcome, "decision": reason, "lead_px": round(lead, 3),
                "latency_ms": latency, "aim_age_ms": aim_age, "click_ack_ms": click_ack,
                "final_capture_to_ack_ms": final_to_ack, "samples": len(history),
                "pointer_events": receipt["events"], "network_attempts": len(requests), "errors": errors}


async def run(args):
    rows = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge" if args.edge else None)
        try:
            async def trial(mode, scenario, speed, target, seed):
                started = time.monotonic()
                if mode == "predictive":
                    row = await predictive_trial(browser, args, scenario, speed, target, seed)
                else:
                    row = await run_trial(browser, args, mode, scenario, speed, target, seed)
                row["trial_wall_ms"] = (time.monotonic() - started) * 1000
                rows.append(row)

            for speed in args.speeds:
                for target in args.targets:
                    for seed in range(1, args.repeats + 1):
                        # Rotate order to distribute browser startup and run order effects.
                        index = (seed - 1) % len(MODES)
                        for mode in MODES[index:] + MODES[:index]:
                            await trial(mode, "moving", speed, target, seed)
            for mode in MODES:
                guards = ("disappear", "cancel") if mode != "predictive" else (
                    "disappear", "crossing", "duplicate", "stop-initial", "stop-pace", "stop-confirm", "stop-dispatch")
                for scenario in guards:
                    await trial(mode, scenario, args.speeds[-1], args.targets[0], 1)
        finally:
            await browser.close()
    summary = {}
    for mode in MODES:
        moving = [r for r in rows if r["mode"] == mode and r["scenario"] == "moving"]
        summary[mode] = {
            "hits": sum(r["outcome"] == "hit" for r in moving), "moving_trials": len(moving),
            "delivered": sum(bool(r["pointer_events"]) for r in moving),
            "start_to_pointerdown_ms": distribution([r["latency_ms"] for r in moving if r["latency_ms"] is not None]),
            "trial_wall_ms": distribution([r["trial_wall_ms"] for r in moving]),
        }
        if mode == "predictive":
            summary[mode]["decisions"] = dict(Counter(r["decision"] for r in moving))
            summary[mode]["final_capture_to_ack_ms"] = distribution(
                [r["final_capture_to_ack_ms"] for r in moving if r["final_capture_to_ack_ms"] is not None])
    return {"platform": platform.system(), "browser": "Edge" if args.edge else "Chromium",
            "browser_version": browser.version, "decision_ms": args.decision_ms,
            "sample_ms": args.sample_ms, "user_pace_ms": args.user_pace_ms,
            "summary": summary, "rows": rows, "guards_passed": all(not r["errors"] for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speeds", type=int, nargs="+", default=[90, 240, 420])
    parser.add_argument("--targets", choices=PALETTE, nargs="+", default=list(PALETTE))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--decision-ms", type=int, default=120)
    parser.add_argument("--sample-ms", type=int, default=15)
    parser.add_argument("--user-pace-ms", type=int, default=120,
                        help="minimum predictive observation time after the first screenshot")
    args = parser.parse_args()
    if not (1 <= len(args.speeds) <= 8 and all(0 < s <= 1200 for s in args.speeds)
            and 1 <= len(args.targets) <= len(PALETTE) and 1 <= args.repeats <= 30
            and 30 <= args.decision_ms <= 1000 and 5 <= args.sample_ms <= 100
            and 0 <= args.user_pace_ms <= 2000):
        parser.error("Trial count, speed or timing outside the supported range.")
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose a fresh report filename.")
    report = asyncio.run(run(args))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report["summary"], indent=2))
    return 0 if report["guards_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
