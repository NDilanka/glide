"""One reviewed laptop workflow. Operate only synthetic inputs in a temp folder."""

import argparse
import json
import platform
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from check_panel import require
from draft_store import DraftStore
from panel import Panel

from native.word_heading import read_back
from office.lo import _read_back

TITLE = "Field review"
BODY = "Pens & ink are ready."
ITEMS = [["Pens", 7], ["Ink", 2]]
REQUEST = (
    f'Pin Coral, then create a document titled "{TITLE}" containing "{BODY}" '
    'then create a bar chart of Pens 7 and Ink 2, then create a PDF containing "Approved inventory."'
)
EXPECTED = [
    {"verb": "pin", "target": "coral"},
    {"verb": "heading", "title": TITLE, "text": BODY},
    {"verb": "chart", "items": ITEMS},
    {"verb": "pdf", "text": "Approved inventory."},
]


def check(args, store):
    root = tk.Tk()
    root.withdraw()
    panel = Panel(root, args)

    def wait():
        deadline = time.monotonic() + 180
        while panel.job:
            root.update()
            time.sleep(0.015)
            if time.monotonic() > deadline:
                raise TimeoutError("Operation timed out")
        return panel.details.get("1.0", "end")

    try:
        with (
            patch("draft_store.default_path", return_value=store.path),
            patch.object(tk.Toplevel, "grab_set"),
        ):
            panel.input.set(REQUEST)
            panel.drafts_button.invoke()
            dlg = panel.draft_dialog
            dlg.withdraw()
            require(not store.path.exists(), "Automatic draft save")
            dlg.name.set("Field run")
            dlg.save()
            require(store.get("Field run") == REQUEST, "Draft storage")
            dlg.destroy()
            panel.input.set("Pin Fern")
            panel.plan_button.invoke()
            wait()
            require(
                panel.actions == [{"verb": "pin", "target": "fern"}],
                "Unexpected first plan",
            )
            panel.drafts_button.invoke()
            dlg = panel.draft_dialog
            dlg.withdraw()
            dlg.saved.selection_set(0)
            dlg.inspect()
            dlg.load_button.invoke()
            require(
                not panel.actions and not panel.job and panel.input.get() == REQUEST,
                "Load retained old approval",
            )
            require(
                store.reset() == 1 and not store.list_names(),
                "Could not reset draft store",
            )
        panel.plan_button.invoke()
        details = wait()
        require(
            panel.actions == EXPECTED and TITLE in details and BODY in details, details
        )
        require(not list(args.output_dir.iterdir()), "Early effect")
        panel.run_button.invoke()
        details = wait()
        require(panel.status.get() == "All approved operations verified.", details)
        files = [p for p in args.output_dir.rglob("*") if p.is_file()]
        require(
            sorted(p.suffix for p in files) == [".docx", ".pdf", ".xlsx"],
            "Unexpected artifact list",
        )
        docs = {p.suffix: p for p in files}
        read_back(docs[".docx"], TITLE, BODY, formatted=True)
        chart = _read_back(docs[".xlsx"], "calc", ITEMS, chart=True)
        require(docs[".pdf"].read_bytes().startswith(b"%PDF-"), "Missing PDF")
        require(
            not panel.actions and str(panel.run_button["state"]) == "disabled",
            "Approval reused",
        )
        return {
            "platform": platform.system(),
            "request": REQUEST,
            "verified_actions": EXPECTED,
            "chart": chart,
            "saved_draft_roundtrip": True,
            "invalidated_prior_plan": True,
            "reset": True,
            "single_use": True,
            "files_before_review": 0,
            "files_published": 3,
        }
    finally:
        panel.close()
        if panel.job:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "planner-python", "warm-ocr"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--execute", required=True, action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        args.output_dir = Path(temp) / "artifacts"
        args.output_dir.mkdir()
        print(
            json.dumps(check(args, DraftStore(Path(temp) / "drafts.sqlite3")), indent=2)
        )
