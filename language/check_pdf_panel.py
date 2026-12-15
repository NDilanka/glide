"""Exercise PDF review and approval in Tk and extract text from the published file."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

from check_panel import require
from panel import Panel

TEXT = "Glide PDF verified: résumé & <plain text>."
REQUEST = f'Create a PDF containing "{TEXT}"'


def check(output_dir, planner_python):
    root = tk.Tk()
    root.withdraw()
    # An explicit PDF request needs no chat inference, including in provider mode.
    base_url = "http://127.0.0.1:1/v1"
    app = Panel(
        root,
        SimpleNamespace(
            base_url=base_url,
            edge=False,
            model=None,
            output_dir=output_dir,
            planner_python=planner_python,
            provider_args=[
                "--provider",
                "openai",
                "--base-url",
                base_url,
                "--provider-model",
                "test",
            ],
            provider_model="test",
            warm_ocr=None,
        ),
    )

    def wait():
        deadline = time.monotonic() + 90
        while app.job is not None:
            root.update()
            if time.monotonic() >= deadline:
                raise TimeoutError(app.status.get())
            time.sleep(0.02)

    try:
        app.input.set(REQUEST)
        app.plan_button.invoke()
        wait()
        details = app.details.get("1.0", "end")
        require(app.actions == [{"verb": "pdf", "text": TEXT}], details)
        require(TEXT in details and ".pdf" in details, details)
        require(not list(output_dir.iterdir()), "Planning published a file")
        app.run_button.invoke()
        wait()
        details = app.details.get("1.0", "end")
        require(app.status.get() == "All approved operations verified.", details)
        require(str(app.run_button["state"]) == "disabled", "Plan can be replayed")
        files = [path for path in output_dir.rglob("*") if path.is_file()]
        require(
            len(files) == 1 and files[0].suffix == ".pdf", "Expected exactly one PDF"
        )
        artifact = files[0]
        receipt = [
            Path(line.removeprefix("Saved to   "))
            for line in details.splitlines()
            if line.startswith("Saved to   ")
        ]
        require(len(receipt) == 1 and receipt[0].samefile(artifact), details)
        require(artifact.read_bytes().startswith(b"%PDF-"), "Missing PDF header")
        prefix = ["wsl.exe", "--exec"] if os.name == "nt" else []
        path = str(artifact.resolve())
        if prefix:
            path = subprocess.check_output(
                [*prefix, "wslpath", "-u", path], encoding="utf-8", timeout=10
            ).strip()
        text = subprocess.check_output(
            [*prefix, "pdftotext", "-enc", "UTF-8", path, "-"],
            encoding="utf-8",
            timeout=10,
        ).strip()
        require(text == TEXT, repr(text))
        return {
            "request": REQUEST,
            "before_approval_files": 0,
            "artifact": artifact.name,
            "text": text,
        }
    finally:
        app.close()
        if app.job is not None:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--execute", required=True, action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="glide-pdf-panel-") as directory:
        print(json.dumps(check(Path(directory), args.planner_python)))
