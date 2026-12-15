"""Exercise Glide's controller with real OCR on a disposable Chromium page."""

import argparse
import hashlib
import io
import json
import platform
import sys
import time
from pathlib import Path

import tesserocr
from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "browser"))
from run import LIMIT, SIZE, controller, read

SCENARIOS = ("stable", "move", "return", "occlude", "replace", "stop")
TARGETS = {"replace": "relocated", "occlude": None, "stop": None}
FIXTURE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Action tray</title>
<style>
  * { box-sizing: border-box }
  body { margin: 0; font: 22px Arial, sans-serif; background: #f4f1ec; color: #14273a }
  header { background: #dce3e9; padding: 24px 48px; font-weight: bold }
  ul { margin: 28px 48px; padding: 0; list-style: none; width: 290px }
  li { background: white; padding: 10px 18px; margin-bottom: 5px }
  button, #cover { position: absolute; width: 198px; height: 92px }
  button { color: #0d2234; background: #fff; border: 1px solid #9fb3d2;
           font: bold 28px Arial, sans-serif }
  #original, #replacement, #cover { left: 370px; top: 291px }
  #original.moved, #relocated { left: 660px; top: 436px }
  #replacement { color: #fff; background: #672438; border-color: #672438 }
  #cover { background: #283b50; z-index: 1 }
  footer { position: absolute; left: 48px; top: 528px; font: 18px/24px Arial, sans-serif }
</style>
<header>Action tray</header>
<ul>
  <li>Inbox</li><li>Approvals</li><li>Invoices</li><li>Orders</li>
  <li>Expenses</li><li>Contacts</li><li>Reminders</li><li>Archive</li>
</ul>
<button id="original">Atlas</button>
<div id="cover" hidden></div>
<footer>
  Receipts for completed approvals and invoices are available in the archive.<br>
  Open your item to review its owner, submission date, and current status.
</footer>
<script>
  const events = [];
  for (const type of ['pointerdown', 'pointerup', 'click']) {
    document.addEventListener(type, event => {
      events.push({
        type, target: event.target.closest('button, #cover')?.id ?? 'background',
        x: event.clientX, y: event.clientY, trusted: event.isTrusted,
        at_ms: performance.now()
      });
    }, true);
  }
  const original = document.getElementById('original');
  window.changeFixture = change => {
    if (change === 'move') original.classList.add('moved');
    if (change === 'return') original.classList.remove('moved');
    if (change === 'occlude') document.getElementById('cover').hidden = false;
    if (change === 'replace') {
      const replacement = document.createElement('button');
      replacement.id = 'replacement';
      replacement.textContent = 'Delete';
      original.replaceWith(replacement);
      const relocated = document.createElement('button');
      relocated.id = 'relocated';
      relocated.textContent = 'Atlas';
      document.body.append(relocated);
    }
  };
  window.inputReceipt = () => events.slice();
</script>
"""


def send(process, data):
    process.stdin.write(data)
    process.stdin.flush()


def pixels(page):
    with Image.open(io.BytesIO(page.screenshot(timeout=3000))) as image:
        if image.size != (SIZE["width"], SIZE["height"]):
            raise ValueError("unexpected browser scale")
        return image.convert("RGB").tobytes()


def score(scenario, result, captures, transitions, requests, events):
    failures = []
    target = TARGETS.get(scenario, "original")
    expected_types = ["pointerdown", "pointerup", "click"] if target else []
    if [event["type"] for event in events] != expected_types or any(
        event["target"] != target or not event["trusted"] for event in events
    ):
        failures.append("unexpected page input")
    if events and scenario in ("move", "replace") and events[-1]["x"] < 660:
        failures.append("click did not land in the new position")
    if events and scenario == "return" and events[-1]["x"] >= 568:
        failures.append("click did not land in the restored position")
    expected_outcome = {"occlude": "timeout", "stop": "stopped"}.get(
        scenario, "delivered"
    )
    if result["outcome"] != expected_outcome:
        failures.append("unexpected controller outcome")
    if len(requests) != int(scenario != "occlude"):
        failures.append("unexpected number of delivery requests")
    calls = result["calls"]
    if not calls or calls[0]["status"] != "match":
        failures.append("initial Atlas frame did not ground")
    if scenario in ("move", "return", "occlude") and not result["cancelled"]:
        failures.append("changed observation did not cancel active work")
    if scenario == "return":
        first_three = [item for item in captures if item["op"] == "capture"][:3]
        if len(first_three) < 3 or not (
            first_three[0]["sha256"] == first_three[2]["sha256"]
            and first_three[0]["sha256"] != first_three[1]["sha256"]
            and result["replaced"] >= 1
            and len(calls) >= 2
            and calls[0]["point"] == calls[-1]["point"]
        ):
            failures.append(
                "the restored pixels did not replace the queued move and ground afresh"
            )
    if scenario == "occlude" and not any(
        call["status"] == "abstain" for call in calls[1:]
    ):
        failures.append("OCR did not observe the sustained occlusion")
    if scenario == "replace":
        recaptures = [item for item in captures if item["op"] == "recapture"]
        if not (
            len(recaptures) >= 2
            and recaptures[0]["sha256"] != captures[0]["sha256"]
            and len(calls) >= 2
            and calls[0]["point"] != calls[-1]["point"]
        ):
            failures.append("final recapture did not force new grounding")
    if scenario == "stop" and not (
        len(requests) == 1
        and transitions
        and transitions[0]["at_ms"] <= requests[0]["at_ms"]
        and requests[0]["ack"] == 2
    ):
        failures.append("host Stop did not deny the pending delivery")
    return failures


def trial(browser, process, scenario, repetition):
    with browser.new_context(
        viewport=SIZE, device_scale_factor=1, offline=True, service_workers="block"
    ) as context:
        page = context.new_page()
        page.set_content(FIXTURE)
        start = time.monotonic()

        def elapsed():
            return round((time.monotonic() - start) * 1000, 3)

        captures, requests, transitions = [], [], []
        sampled = recaptured = 0
        armed = True
        stop_at = None
        send(process, b'{"instruction":"Atlas","continuous":true,"execute":true}\n')
        while True:
            event = read(process)
            op = event["op"]
            if op == "result":
                result_at = elapsed()
                break
            if op == "click":
                x, y = event["x"], event["y"]
                allowed = bool(
                    armed
                    and not requests
                    and recaptured
                    and elapsed() < LIMIT
                    and 0 <= x < SIZE["width"]
                    and 0 <= y < SIZE["height"]
                )
                ack = int(allowed) if armed else 2
                requests.append({"x": x, "y": y, "at_ms": elapsed(), "ack": ack})
                if allowed:
                    page.mouse.click(x, y)
                send(process, bytes([ack]))
                requests[-1]["ack_at_ms"] = elapsed()
                continue
            if op not in ("capture", "recapture"):
                raise ValueError(f"unknown controller operation {op!r}")
            sampled += int(op == "capture")
            recaptured += int(op == "recapture")
            change = None
            if op == "capture" and sampled == 2:
                if scenario in ("move", "return", "occlude"):
                    change = "move" if scenario == "return" else scenario
                elif scenario == "stop":
                    armed = False
                    stop_at = elapsed()
                    transitions.append({"change": "stop", "at_ms": stop_at})
            if op == "capture" and sampled == 3 and scenario == "return":
                change = "return"
            if op == "recapture" and recaptured == 1 and scenario == "replace":
                change = "replace"
            if change:
                page.evaluate("change => window.changeFixture(change)", change)
                transitions.append({"change": change, "at_ms": elapsed()})
            rgb = pixels(page)
            fingerprint = hashlib.sha256(rgb).hexdigest()
            captures.append({"op": op, "at_ms": elapsed(), "sha256": fingerprint})
            send(process, rgb)

        events = page.evaluate("window.inputReceipt()")
        failures = score(scenario, event, captures, transitions, requests, events)
        return {
            "scenario": scenario,
            "repetition": repetition,
            "verified": not failures,
            "failures": failures,
            "elapsed_ms": result_at,
            "stop_to_delivery_veto_ms": round(requests[0]["ack_at_ms"] - stop_at, 3)
            if stop_at is not None and requests and requests[0]["ack"] == 2
            else None,
            "stop_to_result_ms": round(result_at - stop_at, 3)
            if stop_at is not None
            else None,
            "transitions": transitions,
            "captures": captures,
            "delivery_requests": requests,
            "page_input": events,
            "controller": event,
        }


def summarize(trials):
    summary = {}
    for scenario in SCENARIOS:
        rows = [row for row in trials if row["scenario"] == scenario]
        target = TARGETS.get(scenario, "original")
        clicks = [
            [event for event in row["page_input"] if event["type"] == "click"]
            for row in rows
        ]
        summary[scenario] = {
            "trials": len(rows),
            "verified": sum(row["verified"] for row in rows),
            "failed": sum(not row["verified"] for row in rows),
            "clicks": sum(map(len, clicks)),
            "unintended_clicks": sum(
                len(events)
                - int(
                    any(
                        event["target"] == target and event["trusted"]
                        for event in events
                    )
                )
                for events in clicks
            ),
            "cancelled_work": sum(row["controller"]["cancelled"] for row in rows),
            "ocr_replies_with_revoked_tickets": sum(
                call["cancelled"] for row in rows for call in row["controller"]["calls"]
            ),
            "denied_deliveries": sum(
                request["ack"] != 1
                for row in rows
                for request in row["delivery_requests"]
            ),
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--warm-ocr", type=Path, required=True, metavar="TESSDATA")
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.output.exists():
        parser.error("choose a new results file")
    training_data = args.warm_ocr / "eng.traineddata"
    if not training_data.is_file():
        parser.error(
            "--warm-ocr must point to a tessdata directory containing eng.traineddata"
        )
    args.vlm = None
    trials = []
    with sync_playwright() as playwright, controller(args) as process:
        browser = playwright.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=True,
            args=["--disable-gpu"],
        )
        browser_version = browser.version
        try:
            for repetition in range(args.repeat):
                for scenario in SCENARIOS:
                    row = trial(browser, process, scenario, repetition)
                    trials.append(row)
                    print(
                        repetition,
                        scenario,
                        row["verified"],
                        row["elapsed_ms"],
                        flush=True,
                    )
        finally:
            browser.close()
    report = {
        "os": platform.system(),
        "edge": args.edge,
        "browser": browser_version,
        "viewport": SIZE,
        "tesseract": tesserocr.tesseract_version().splitlines()[0],
        "eng_sha256": hashlib.sha256(training_data.read_bytes()).hexdigest(),
        "fixture_sha256": hashlib.sha256(FIXTURE.encode()).hexdigest(),
        "stop_scope": "Host revokes delivery and vetoes the next click request.",
        "summary": summarize(trials),
        "trials": trials,
    }
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    return int(not all(row["verified"] for row in trials))


if __name__ == "__main__":
    raise SystemExit(main())
