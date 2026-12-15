"""Exercise the panel on the isolated Linux display, including the Escape binding."""

import argparse
import json
import os
import time
import tkinter as tk
from pathlib import Path

from panel import Panel
from PIL import ImageGrab


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warm-ocr", required=True, type=Path)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    if not os.environ.get("GLIDE_XVFB_PID"):
        parser.error("launch using browser/isolated.py")
    root = tk.Tk()
    host = Panel(root, args.warm_ocr, False)
    results = {}

    def wait_for(predicate):
        deadline = time.monotonic() + 30
        while not predicate():
            root.update()
            time.sleep(0.012)
            check(time.monotonic() < deadline, host.status.get())

    try:
        root.update()
        root.focus_force()
        host.inputs[-2].invoke()
        wait_for(lambda: host.viewer is None)
        check("No input" in host.status.get(), host.status.get())
        results["preview"] = host.status.get()
        host.inputs[-1].invoke()
        wait_for(lambda: "Looking for Reports" in host.status.get())
        old = host.viewer
        root.event_generate("<Escape>")
        wait_for(lambda: host.viewer is None)
        check(
            old.stop.is_set() and host.status.get().startswith("Stopped"),
            host.status.get(),
        )
        results["escape"] = host.status.get()
        for task in ("files", "browser", "notes"):
            host.task.set(task)
            host.inputs[-1].invoke()
            check(host.viewer is not old and old.stop.is_set(), "reused authorization")
            host.viewer.delay = 0.12
            wait_for(lambda: host.viewer is None)
            check("verified." in host.status.get(), host.status.get())
            results[task] = host.status.get()
        root.update()
        if args.screenshot:
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab(
                bbox=(x, y, x + root.winfo_width(), y + root.winfo_height()),
                xdisplay=os.environ["DISPLAY"],
            ).save(args.screenshot)
        print(json.dumps(results, indent=2))
    finally:
        host.close()
        if host.viewer is not None:
            root.mainloop()


if __name__ == "__main__":
    main()
