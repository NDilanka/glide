"""Drive an invisible panel, verify the plan before approval and read both output files."""

import argparse
import json
import platform
import tempfile
import time
import tkinter as tk
from pathlib import Path

from panel import Panel

from office.lo import _read_back

TEXT = "The team meets at noon."
REQUEST = f"Pin Coral, then create a document containing “{TEXT}” Then make a spreadsheet with Pens 7 and Ink 2."
EXPECTED = [
    {"verb": "pin", "target": "coral"},
    {"verb": "write", "text": TEXT},
    {"verb": "sheet", "items": [["Pens", 7], ["Ink", 2]]},
]


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def check(args):
    root = tk.Tk()
    root.withdraw()
    app = Panel(root, args)

    def wait():
        deadline = time.monotonic() + 180
        while app.job is not None:
            root.update()
            time.sleep(0.02)
            if time.monotonic() > deadline:
                app.stop()
                raise TimeoutError("Panel timed out")

    try:
        root.update()
        app.input.set(REQUEST)
        app.plan_button.invoke()
        app.stop_button.invoke()
        wait()
        require(
            not app.actions and not list(args.output_dir.iterdir()),
            "Stop failed during planning",
        )
        app.plan_button.invoke()
        wait()
        require(
            app.actions == EXPECTED,
            f"Withheld unexpected proposal {app.actions!r} / {app.status.get()}",
        )
        app.input.set("Pin Fern")
        require(
            not app.actions and str(app.run_button["state"]) == "disabled",
            "Editing retained approval",
        )
        app.input.set(REQUEST)
        app.plan_button.invoke()
        wait()
        require(
            app.actions == EXPECTED and not list(args.output_dir.iterdir()),
            "Changed proposal or early delivery",
        )
        app.run_button.invoke()
        wait()
        require(
            "All approved operations verified" in app.status.get(),
            app.details.get("1.0", "end"),
        )
        require(
            not app.actions and str(app.run_button["state"]) == "disabled",
            "Plan replay possible",
        )
        docs = list(args.output_dir.glob("*/*.docx"))
        books = list(args.output_dir.glob("*/*.xlsx"))
        require(len(docs) == len(books) == 1, "Unexpected artifacts")
        report = {
            "platform": platform.system(),
            "request": REQUEST,
            "actions": EXPECTED,
            "cancel_during_planning": True,
            "edit_invalidates_plan": True,
            "single_use": True,
            "verified": app.status.get(),
            "document": _read_back(docs[0], "writer", TEXT),
            "spreadsheet": _read_back(books[0], "calc", EXPECTED[2]["items"]),
        }
        return report
    finally:
        app.close()
        if app.job is not None:
            root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--execute", required=True, action="store_true")
    for name in ("model", "planner-python", "warm-ocr", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused report name")
    with tempfile.TemporaryDirectory(prefix="glide-panel-") as run:
        args.output_dir = Path(run)
        report = check(args)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    print(report["verified"])


if __name__ == "__main__":
    main()
