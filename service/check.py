"""Exercise the real service and GGUF, including cancellation during inference."""

import argparse
import json
import time

from service.client import Client


def verify(python, model):
    result = {}
    before = time.monotonic()
    with Client(python, model) as client:
        first = client.plan("Archive Atlas, then pin Fern")
        second = client.plan("Pin Coral, then do not download Lemon")
        cancel = client.plan("Pin Quartz, then archive Cedar, then download Mocha")
        queued = client.plan("Download Basil")
        client.cancel(queued)
        events = {task: [] for task in (first, second, cancel, queued)}
        pending = set(events)
        requested = None
        while pending:
            event = client.receive()
            task = event["task"]
            events[task].append(
                {k: v for k, v in event.items() if k not in {"session", "task"}}
            )
            if event["event"] == "proposal" and task == cancel and event["index"] == 1:
                requested = time.monotonic()
                client.cancel(cancel)
            if event["event"] in {"complete", "clarify", "cancelled", "failed"}:
                if task == cancel and requested is not None:
                    result["cancel_reply_ms"] = round(
                        1000 * (time.monotonic() - requested), 1
                    )
                pending.remove(task)

        def sequence(task):
            return [e["event"] for e in events[task]]

        if sequence(first) != ["queued", "started", "proposal", "proposal", "complete"]:
            raise ValueError("Incomplete first task")
        if [e["action"] for e in events[first] if "action" in e] != [
            {"verb": "archive", "target": "atlas"},
            {"verb": "pin", "target": "fern"},
        ]:
            raise ValueError("Unexpected first proposal")
        if sequence(second) != ["queued", "started", "proposal", "clarify"]:
            raise ValueError("Expected clarification after the second task's preview")
        if sequence(cancel) != ["queued", "started", "proposal", "cancelled"]:
            raise ValueError("Expected cancellation during the final inference")
        if sequence(queued) != ["queued", "cancelled"]:
            raise ValueError("Queued task started after cancellation")
        result["events"] = events
    result["elapsed_seconds"] = round(time.monotonic() - before, 3)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner-python", required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.planner_python, args.model), indent=2))


if __name__ == "__main__":
    main()
