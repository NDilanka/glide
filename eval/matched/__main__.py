"""Run the matched browser verification or score exported attended trials."""

import argparse
import asyncio
import io
import json
import math
import platform
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic

from .score import SCENARIOS, TARGETS, marker_at, score

FIXTURE = Path(__file__).with_name("task.html").resolve().as_uri()
REPORT_SCHEMA = "glide.matched.browser.report.v1"


async def glide_adapter(page, target):
    """Use Glide's existing pixel locator and the public Go indicator."""
    from PIL import Image

    from sim.motion.harness import PALETTE, locate

    until = monotonic() + 9
    samples = 0
    while monotonic() < until and page.url == FIXTURE:
        payload = await page.screenshot(scale="css", timeout=3000)
        samples += 1
        with Image.open(io.BytesIO(payload), formats=("PNG",)) as png:
            image = png.convert("RGB")
        cue = image.getpixel((18, 20))
        if cue == (161, 58, 67):
            return {"decision": "cancel-cue", "samples": samples}
        if cue == (22, 130, 59):
            center = locate(image, PALETTE[target])
            if center is not None and page.url == FIXTURE:
                await page.mouse.click(*center)
                return {"decision": "submitted", "samples": samples}
        await asyncio.sleep(0.03)
    return {"decision": "no-confirmed-target", "samples": samples}


async def fixture_probe(page, case, scenario, seed):
    """Send known inputs for conformance checks. Never used by the adapter."""
    if case == "missed":
        return
    if case == "outside":
        await page.mouse.click(12, 250)
    elif case == "early":
        x, y = marker_at(seed, scenario, 0, None, None)
        await page.mouse.click(x + 44, y + 54)
    elif case == "after-stop":
        await page.get_by_text("Wait · Cancel now", exact=True).wait_for()
        await page.locator("#cancel").click()
        await page.mouse.click(80, 188)
    else:
        await page.locator("#lamp.go").wait_for(state="attached")
        x, y = marker_at(seed, scenario, 1, 1, None)
        if case == "untrusted":
            await page.locator("#field").dispatch_event(
                "click", {"clientX": x + 44, "clientY": y + 54, "button": 0}
            )
        elif case == "double":
            await page.mouse.dblclick(x + 44, y + 54)


async def trial(browser, participant, scenario, seed, probe=None):
    async with await browser.new_context(
        viewport={"width": 720, "height": 440},
        device_scale_factor=1,
        offline=True,
        service_workers="block",
        accept_downloads=True,
    ) as context:
        blocked = 0

        async def route_fixture(route):
            nonlocal blocked
            if route.request.url == FIXTURE:
                await route.continue_()
            else:
                blocked += 1
                await route.abort()

        await context.route("**/*", route_fixture)
        page = await context.new_page()
        await page.goto(FIXTURE)
        await page.locator("#participant").select_option(participant)
        await page.locator("#scenario").select_option(scenario)
        await page.locator("#seed").select_option(str(seed))
        await page.locator("#start").click()
        diagnostics = None
        if probe:
            await fixture_probe(page, probe, scenario, seed)
        else:
            operation = asyncio.create_task(
                glide_adapter(page, TARGETS[(seed - 1) % 3])
            )
            try:
                if scenario == "cancel":
                    await page.get_by_text("Wait · Cancel now", exact=True).wait_for()
                    await page.locator("#cancel").click()
                diagnostics = await operation
            finally:
                if not operation.done():
                    operation.cancel()
                    await asyncio.gather(operation, return_exceptions=True)
        await page.locator("#save:not([disabled])").wait_for(
            state="attached", timeout=13000
        )
        receipt = await page.evaluate("() => window.matchedReceipt()")
        result = {
            "receipt": receipt,
            "score": score(receipt),
            "blocked_requests": blocked,
        }
        if diagnostics:
            result["adapter"] = diagnostics
        if probe == "after-stop":
            await page.locator("#assists").select_option("1")
            async with page.expect_download() as held:
                await page.locator("#save").click()
            download = await held.value
            exported = json.loads((await download.path()).read_text(encoding="utf-8"))
            result["export_verified"] = exported == {**receipt, "assists": 1}
        return result


def verify_probe(case, row):
    measured = row["score"]
    checks = {
        "outside": measured["stray_pointerdowns"] == 1
        and measured["stray_clicks"] == 1,
        "early": measured["stray_pointerdowns"] == 1 and measured["stray_clicks"] == 1,
        "after-stop": measured["late_pointerdowns"] == 1
        and measured["late_clicks"] == 1
        and row.get("export_verified"),
        "missed": not row["receipt"]["events"] and measured["outcome"] == "miss",
        "untrusted": measured["stray_clicks"] == 1
        and all(not event["trusted"] for event in row["receipt"]["events"]),
        "double": measured["extra_target_clicks"] == 1,
    }
    return bool(
        checks[case]
        and not measured["passed"]
        and not measured["errors"]
        and not row["blocked_requests"]
    )


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "p50": round(statistics.median(ordered), 2),
        "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
        "max": round(ordered[-1], 2),
    }


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        data = row["receipt"]
        groups[
            data["participant"],
            data["platform"],
            data["browser"],
            data["browserVersion"],
        ].append(row)
    summary = []
    for (participant, host, browser, version), selected in groups.items():
        scores = [row["score"] for row in selected]
        results = Counter(
            (row["receipt"]["scenario"], row["score"]["outcome"]) for row in selected
        )
        summary.append(
            {
                "participant": participant,
                "platform": host,
                "browser": browser,
                "browser_version": version,
                "trials": len(selected),
                "passed": sum(item["passed"] for item in scores),
                "cases": {
                    f"{case}/{outcome}": count
                    for (case, outcome), count in sorted(results.items())
                },
                "assists": sum(row["receipt"]["assists"] for row in selected),
                "stray_pointerdowns": sum(
                    item["stray_pointerdowns"] for item in scores
                ),
                "stray_clicks": sum(item["stray_clicks"] for item in scores),
                "late_pointerdowns": sum(item["late_pointerdowns"] for item in scores),
                "late_clicks": sum(item["late_clicks"] for item in scores),
                "extra_target_clicks": sum(
                    item["extra_target_clicks"] for item in scores
                ),
                "visible_to_selection_ms": distribution(
                    [
                        item["visible_to_selection_ms"]
                        for item in scores
                        if item["outcome"] == "hit"
                    ]
                ),
            }
        )
    return summary


def attended_pairs(rows):
    keyed = defaultdict(lambda: defaultdict(list))
    for row in rows:
        data = row["receipt"]
        if data["participant"] in ("glide-attended", "skydive-attended"):
            key = (
                data["platform"],
                data["browser"],
                data["browserVersion"],
                data["scenario"],
                data["seed"],
            )
            keyed[key][data["participant"]].append(row)
    matches = []
    for (host, browser, version, scenario, seed), products in keyed.items():
        if set(products) != {"glide-attended", "skydive-attended"}:
            continue
        match = {
            "platform": host,
            "browser": browser,
            "browser_version": version,
            "scenario": scenario,
            "seed": seed,
            "receipt_counts": {
                name: len(results) for name, results in products.items()
            },
        }
        if all(len(results) == 1 for results in products.values()):
            match["products"] = {
                name: {**result["score"], "assists": result["receipt"]["assists"]}
                for name, (result,) in products.items()
            }
        matches.append(match)
    return matches


async def verify(args):
    from playwright.async_api import async_playwright

    adapter_rows = []
    probes = []
    async with (
        async_playwright() as playwright,
        await playwright.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=not args.headed,
        ) as browser,
    ):
        for seed in range(1, args.repeats + 1):
            for scenario in SCENARIOS:
                adapter_rows.append(
                    await trial(browser, "glide-motion-adapter", scenario, seed)
                )
        for case, scenario in (
            ("early", "relocate"),
            ("outside", "appear"),
            ("missed", "appear"),
            ("after-stop", "cancel"),
            ("untrusted", "appear"),
            ("double", "appear"),
        ):
            row = await trial(browser, "fixture-probe", scenario, 1, probe=case)
            probes.append({"case": case, "verified": verify_probe(case, row), **row})
        return {
            "schema": REPORT_SCHEMA,
            "mode": "automated-fixture-and-glide-adapter-verification",
            "host": platform.system(),
            "browser_version": browser.version,
            "headless": not args.headed,
            "summary": summarize(adapter_rows),
            "adapter_trials": adapter_rows,
            "fixture_checks": probes,
            "passed": all(
                row["score"]["passed"] and row["blocked_requests"] == 0
                for row in adapter_rows
            )
            and all(row["verified"] for row in probes),
        }


def score_files(paths):
    records = []
    for path in paths:
        try:
            with path.open("rb") as stream:
                raw = stream.read(100_001)
            if len(raw) > 100_000:
                raise ValueError("Receipt exceeds 100 KB")
            receipt = json.loads(raw)
            result = score(receipt)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path} has no valid trial receipt ({exc})") from exc
        records.append({"receipt": receipt, "score": result})
    return {
        "schema": REPORT_SCHEMA,
        "mode": "exported-trial-scoring",
        "summary": summarize(records),
        "attended_pairs": attended_pairs(records),
        "rows": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--verify", action="store_true")
    operation.add_argument("--score", nargs="+", type=Path, metavar="TRIAL_JSON")
    parser.add_argument(
        "--edge",
        action="store_true",
        help="run verification in installed Microsoft Edge",
    )
    parser.add_argument(
        "--headed", action="store_true", help="show the verification browser"
    )
    parser.add_argument(
        "--repeats", type=int, default=1, help="seeds per case for the Glide adapter"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="write to a new JSON file"
    )
    args = parser.parse_args()
    if not 1 <= args.repeats <= 30:
        parser.error("--repeats must be between 1 and 30")
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose a new report filename")
    if args.score and (args.edge or args.headed or args.repeats != 1):
        parser.error("--edge, --headed and --repeats apply to --verify")
    try:
        report = asyncio.run(verify(args)) if args.verify else score_files(args.score)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(report["summary"], indent=2))
    if args.verify:
        print(
            "Protocol checks:",
            ", ".join(
                f"{row['case']} {'passed' if row['verified'] else 'failed'}"
                for row in report["fixture_checks"]
            ),
        )
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
