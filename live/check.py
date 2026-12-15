"""Qualify the observation loop in isolated Chromium/Edge contexts only."""

import argparse
import json
import platform
import threading
from contextlib import closing
from pathlib import Path

from playwright.sync_api import sync_playwright

from .agent import DESKTOP, act, open_app
from .stream import Model
from .vision import Vision

FIELD = Path(__file__).with_name("dispatch.html")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def check(browser, model, vision):
    cases = [
        ("Please pin the Quartz note", "Unpin", ["Notes", "Quartz", "Pin"], "quartz"),
        (
            "Archive the April invoice in Files",
            "Document moved",
            ["Files", "Invoices", "April", "Archive"],
            "april",
        ),
        (
            "Download Mocha in Browser",
            "Downloaded",
            ["Browser", "Mocha", "Save"],
            "mocha",
        ),
        (
            'Open the area for employees and add member "Rae" to Design',
            "Rae joined Design",
            [
                "Staff",
                "Type Rae into Full name",
                "Select Design in Group",
                "Add member",
            ],
            "Rae",
        ),
    ]
    rows = []
    for seed, (task, target, expected, item) in enumerate(cases):
        form = item == "Rae"
        page = open_app(browser, FIELD if form else DESKTOP, seed)
        downloads = []
        page.on("download", downloads.append)
        before = None if form else page.evaluate("receipt()")

        # Change only pixels after sending an ambiguous navigation choice to
        # the model. A semantic-only recheck would miss this transition.
        def perturb(page=page):
            page.evaluate("document.body.style.backgroundColor = '#cadfd9'")

        approved = []

        def review(name, state, approved=approved, expected=expected):
            return len(approved) < len(expected) and name == expected[len(approved)]

        try:
            result = act(
                page,
                model,
                task,
                lambda s, target=target: target in s["view"],
                threading.Event(),
                review,
                after_send=perturb if form else None,
                delivered=approved.append,
                vision=None if form else vision,
            )
            require(
                result["actions"] == expected and result["reason"] == "observed",
                str(result),
            )
            if form:
                require(
                    result["discarded"] >= 1 and result["while_planning"] > 0,
                    "stale decision not discarded",
                )
                require(
                    page.evaluate("JSON.parse(localStorage.getItem('member'))")
                    == {"name": "Rae", "group": "Design"},
                    "wrong member",
                )
            else:
                after = page.evaluate("receipt()")
                if item == "quartz":
                    next(n for n in before["notes"] if n["id"] == item)["pinned"] = True
                elif item == "april":
                    next(f for f in before["files"] if f["id"] == item)["folder"] = (
                        "archive"
                    )
                else:
                    require(
                        len(downloads) == 1
                        and downloads[0].suggested_filename == "mocha.txt"
                        and downloads[0].path().read_bytes() == b"Mocha report\n",
                        "wrong download",
                    )
                    before["downloads"].append(
                        {"filename": "mocha.txt", "content": "Mocha report\n"}
                    )
                require(
                    all(before[k] == after[k] for k in ("files", "notes", "downloads")),
                    "extra or missing effect",
                )
                require(
                    len(after["clicks"]) == len(expected)
                    and all(c["target"] != "stray" for c in after["clicks"]),
                    "stray click",
                )
                require(result["ocr_checks"] == len(expected), "unverified controls")
            rows.append({"request": task, **result, "verified": True})
            print(json.dumps(rows[-1]), flush=True)
        finally:
            page.context.close()
    # Test that changing the UI during human review cannot transfer approval.
    page = open_app(browser)

    def changed(name, state):
        page.evaluate("document.body.style.filter='invert(1)'")
        return True

    try:
        approvals = iter([changed, lambda *_: False])
        row = act(
            page,
            model,
            "Open Notes",
            lambda s: "Notebook" in s["view"],
            threading.Event(),
            lambda *args: next(approvals)(*args),
        )
        require(
            row["discarded"] == 1
            and row["reason"] == "declined"
            and page.evaluate("receipt().clicks") == [],
            "stale approval used",
        )
        flag = threading.Event()

        def cancel(*_):
            flag.set()
            return True

        try:
            act(page, model, "Open Notes", lambda s: False, flag, cancel)
            raise AssertionError("Stop ignored")
        except InterruptedError:
            require(not page.evaluate("receipt().clicks"), "effect after stop")
    finally:
        page.context.close()
    return {
        "system": platform.system(),
        "runs": rows,
        "stop_before_delivery": True,
        "changed_during_review": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with (
        sync_playwright() as pw,
        closing(Model(args.planner_python, args.model)) as model,
        closing(Vision(args.tessdata)) as vision,
        closing(
            pw.chromium.launch(
                channel="msedge" if args.edge else None, args=["--disable-gpu"]
            )
        ) as browser,
    ):
        report = check(browser, model, vision)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
