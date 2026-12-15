"""Exercise real CPU crop transcription, freshness, and approval in Chromium."""

import argparse
import json
import threading
import time
from contextlib import closing
from dataclasses import asdict

from playwright.sync_api import sync_playwright

from .agent import open_app
from .check import require
from .preview import APPS
from .stream import SURFACE, Stream
from .vlm import CropWorker, inspect, worker_arguments


def recolor(page):
    page.evaluate("document.body.style.backgroundColor = '#b5c6d6'")


def check_case(browser, worker, case):
    page = open_app(browser, APPS["Directory"])
    try:
        page.evaluate("""() => {
            window.clicked = [];
            document.addEventListener('click', event =>
                window.clicked.push(event.target.textContent.trim()), true);
        }""")
        if case == "label mismatch":
            page.get_by_role("button", name="Staff").evaluate("""button => {
                button.setAttribute('aria-label', 'Staff');
                button.textContent = 'Equipment';
            }""")
        frames = []
        reviews = []
        stream = Stream(page, threading.Event(), on_change=frames.append)

        def change_during_inference():
            try:
                worker.send(b"second request")
            except RuntimeError:
                pass
            else:
                raise AssertionError("Worker accepted a second pending crop")
            before = page.evaluate(SURFACE)
            recolor(page)
            require(before == page.evaluate(SURFACE), "Color change altered DOM state")

        def review(label, answer, _crop):
            reviews.append((label, answer))
            require(not page.evaluate("window.clicked"), "Click preceded review")
            if case == "stale review":
                recolor(page)
                stream.capture()
            return case != "review declined"

        started = time.monotonic()
        result = inspect(
            stream,
            worker,
            "Staff",
            review,
            after_send=change_during_inference if case == "stale inference" else None,
        )
        overall = round((time.monotonic() - started) * 1000)
        actual = page.evaluate("window.clicked")
        require(result.outcome == case, f"Expected {case}, got {result}")
        expected_hit = case in ("stale review", "delivered")
        require(worker.last_cached == expected_hit, "Unexpected crop reuse")
        if not expected_hit:
            require(stream.overlap > 0, "No sampling during inference")
        expected_reviews = int(case not in ("stale inference", "label mismatch"))
        require(len(reviews) == expected_reviews, f"Unexpected reviews: {reviews}")
        if case == "label mismatch":
            require(result.transcription.casefold() == "equipment", str(result))
        if case.startswith("stale"):
            require(stream.discards == 1 and len(frames) >= 2, "Stale frame survived")
        delivered = case == "delivered"
        require(actual == (["Staff"] if delivered else []), f"Wrong clicks: {actual}")
        require(page.locator("main").is_visible() == delivered, "Wrong app effect")
        print(
            json.dumps(
                {
                    **asdict(result),
                    "cached": worker.last_cached,
                    "overall_ms": overall,
                    "captured_during_inference": stream.overlap,
                    "discarded": stream.discards,
                    "clicks": actual,
                }
            ),
            flush=True,
        )
    finally:
        page.context.close()


def check(browser, worker):
    for case in (
        "stale inference",
        "label mismatch",
        "review declined",
        "stale review",
        "delivered",
    ):
        check_case(browser, worker, case)

    page = open_app(browser, APPS["Directory"])
    stop = threading.Event()
    try:
        try:
            inspect(
                Stream(page, stop),
                worker,
                "Equipment",
                lambda *_: True,
                after_send=stop.set,
            )
        except InterruptedError:
            require(not page.locator("main").is_visible(), "Click followed Stop")
            require(not worker.last_cached, "Expected an uncached request")
            print("PASS: Stop interrupted the pending crop before dispatch.")
        else:
            raise AssertionError("Stop did not interrupt the VLM controller")
    finally:
        page.context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    worker_arguments(parser)
    args = parser.parse_args()
    with (
        sync_playwright() as pw,
        closing(
            pw.chromium.launch(
                channel="msedge" if args.edge else None, args=["--disable-gpu"]
            )
        ) as browser,
        closing(CropWorker(args.vlm_python, args.model_dir)) as worker,
    ):
        check(browser, worker)
