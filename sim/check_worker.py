"""Test the panel worker and Stop latch without opening a desktop window."""

import argparse
import json
from pathlib import Path

from panel import Viewer


class StopAfterFirstClick(Viewer):
    def show(self, page, word, step):
        super().show(page, word, step)
        if step is not None and step["outcome"] == "delivered":
            self.stop.set()


def check(args):
    for task, execute, interrupt in [
        ("files", False, False),
        ("files", True, True),
        ("files", True, False),
        ("browser", True, False),
        ("notes", True, False),
    ]:
        viewer = StopAfterFirstClick(0) if interrupt else Viewer(0)
        viewer.run(task, execute, args.warm_ocr, args.edge)
        while True:
            event = viewer.events.get_nowait()
            if event[0] != "frame":
                break
        if event[0] != "result":
            raise RuntimeError(event[1])
        row = event[1]
        clicks = [item["target"] for item in row["after"]["clicks"]]
        if interrupt:
            if (
                row["errors"] != ["stopped"]
                or clicks != ["launch-files"]
                or row["before"]["files"] != row["after"]["files"]
            ):
                raise RuntimeError("Stop failed")
        elif row["errors"]:
            raise RuntimeError(row["errors"])
        yield {
            "task": task,
            "execute": execute,
            "interrupted": interrupt,
            "clicks": clicks,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warm-ocr", required=True, type=Path)
    parser.add_argument("--edge", action="store_true")
    print(json.dumps(list(check(parser.parse_args())), indent=2))
