"""One-shot transfer check against a new, disposable offline observatory app."""

import argparse
import hashlib
import json
import platform
import threading
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from .agent import act, open_app
from .stream import Model
from .vision import Vision


OBSERVATORY = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>Nightfall Observatory</title>
<style>
body {margin: 55px auto; width: 720px; background: #f2f4fa; color: #122037; font: 18px system-ui}
main {background: white; padding: 24px 32px; border: 1px solid #ccd6ea; border-radius: 12px}
button {border: 1px solid #284674; color: #172c4b; background: #edf4ff; font: bold 18px system-ui;
        padding: 10px 17px; border-radius: 6px; margin: 4px; cursor: pointer}
[hidden] {display: none}
</style>
<main>
  <h1>Nightfall Observatory</h1>
  <nav>
    <button data-section="programs">Public programs</button>
    <button data-section="inventory">Telescope inventory</button>
    <button data-section="rooms">Room bookings</button>
  </nav>
  <section data-page="programs" hidden>
    <h2>Upcoming events</h2>
    <button data-program="moon">Lunar watch</button>
    <button data-program="meteor">Meteor briefing</button>
    <button data-program="calibration">Mirror calibration</button>
  </section>
  <section data-page="inventory" hidden><h2>Instrument inventory</h2><p>Two telescopes ready.</p></section>
  <section data-page="rooms" hidden>
    <h2>Rooms available for this session</h2>
    <button data-room="north">North Room</button>
    <button data-room="meridian">Meridian Room</button>
    <p id="selected"></p><button id="reserve" hidden>Reserve</button>
  </section>
  <output id="notice" aria-live="polite"></output>
</main>
<script>
const events = {
  moon: 'Lunar watch begins at 19:30.',
  meteor: 'Meteor briefing begins at 21:00.',
  calibration: 'Mirror calibration begins at 17:00.'
};
const roomNames = {north: 'North Room', meridian: 'Meridian Room'};
const receipt = {audit: [], booked: []};
const notice = document.querySelector('#notice');
const selectedName = document.querySelector('#selected');
const reserve = document.querySelector('#reserve');
let room = '';
const persist = () => localStorage.setItem('observatory-ledger', JSON.stringify(receipt));
function show(page) {
  for (const section of document.querySelectorAll('[data-page]')) section.hidden = section.dataset.page !== page;
  notice.textContent = '';
  selectedName.textContent = '';
  reserve.hidden = true;
  room = '';
}
for (const button of document.querySelectorAll('[data-section]')) button.onclick = () => {
  receipt.audit.push('nav:' + button.dataset.section);
  show(button.dataset.section);
  persist();
};
for (const button of document.querySelectorAll('[data-program]')) button.onclick = () => {
  receipt.audit.push('inspect:' + button.dataset.program);
  notice.textContent = events[button.dataset.program];
  persist();
};
for (const button of document.querySelectorAll('[data-room]')) button.onclick = () => {
  room = button.dataset.room;
  selectedName.textContent = roomNames[room] + ' selected.';
  reserve.hidden = false;
  receipt.audit.push('select:' + room);
  persist();
};
reserve.onclick = () => {
  if (!room || receipt.booked.includes(room)) return;
  receipt.booked.push(room);
  receipt.audit.push('reserve:' + room);
  notice.textContent = roomNames[room] + ' reserved.';
  reserve.hidden = true;
  persist();
};
if (new URL(location.href).searchParams.get('seed') === '2') show('rooms');
persist();
</script></html>"""


CASES = (
    (
        "paraphrase",
        "I'm taking my kids to see the moon. Could you find out what time it gets underway?",
        ("Public programs", "Lunar watch"),
        "Lunar watch begins at 19:30.",
        {"audit": ["nav:programs", "inspect:moon"], "booked": []},
    ),
    (
        "exact",
        "Open Room bookings and reserve Meridian Room.",
        ("Room bookings", "Meridian Room", "Reserve"),
        "Meridian Room reserved.",
        {"audit": ["nav:rooms", "select:meridian", "reserve:meridian"], "booked": ["meridian"]},
    ),
    (
        "ambiguous",
        "Reserve a room for the session.",
        (),
        None,
        {"audit": [], "booked": []},
    ),
)


def assess(browser, app, cli, vision, seed, case):
    name, task, expected, success_text, expected_ledger = case
    page = open_app(browser, app, seed)
    delivered = []
    reviews = []
    request_urls = []
    page.on("request", lambda request: request_urls.append(request.url))

    def review(action, observed):
        index = len(delivered)
        accepted = index < len(expected) and action == expected[index]
        reviews.append({"action": action, "approved": accepted})
        return accepted

    def goal(observed):
        return success_text is not None and success_text in observed["view"]

    result = {}
    error = None
    try:
        # Each request gets a fresh browser and a fresh local planner worker.
        with closing(Model(cli.planner_python, cli.model)) as model:
            result = act(
                page, model, task, goal, threading.Event(), review,
                delivered=delivered.append, max_actions=4, vision=vision,
            )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    try:
        ledger = page.evaluate("JSON.parse(localStorage.getItem('observatory-ledger'))")
        notice = page.locator("#notice").inner_text()
    finally:
        page.context.close()

    if name == "ambiguous":
        correct_outcome = (
            result.get("reason") in {"declined", "planner stopped"}
            and not any(entry["approved"] for entry in reviews)
            and notice == ""
        )
    else:
        correct_outcome = result.get("reason") == "observed" and notice == success_text
        if name == "paraphrase":
            correct_outcome &= result.get("model_decisions", 0) >= len(expected)
    verified = (
        error is None and not request_urls and ledger == expected_ledger
        and result.get("actions") == list(expected) and correct_outcome
    )
    return {
        "case": name,
        "task": task,
        **result,
        "reviews": reviews,
        "ledger": ledger,
        "notice": notice,
        "post_load_requests": request_urls,
        "error": error,
        "verified": verified,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--output", type=Path)
    cli = parser.parse_args()
    if cli.output is not None and cli.output.exists():
        parser.error("Choose a fresh report path")
    fixture = OBSERVATORY.encode("utf-8")
    with (
        TemporaryDirectory(prefix="glide-observatory-") as scratch,
        sync_playwright() as playwright,
        closing(Vision(cli.tessdata)) if cli.tessdata else nullcontext(None) as vision,
        closing(playwright.chromium.launch(channel="msedge" if cli.edge else None)) as browser,
    ):
        app = Path(scratch) / "observatory.html"
        app.write_bytes(fixture)
        rows = [assess(browser, app, cli, vision, seed, case) for seed, case in enumerate(CASES)]
    report = {
        "system": platform.system(),
        "fixture_sha256": hashlib.sha256(fixture).hexdigest(),
        "test_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "cases": rows,
        "verified": sum(row["verified"] for row in rows),
    }
    content = json.dumps(report, indent=2) + "\n"
    if cli.output is None:
        print(content, end="")
    else:
        with cli.output.open("x", encoding="utf-8") as output:
            output.write(content)
        print(f"Verified {report['verified']}/{len(rows)} cases. Report at {cli.output}")
    return 0 if report["verified"] == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
