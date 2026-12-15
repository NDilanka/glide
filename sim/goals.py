"""Execute a validated goal on a fresh offline desktop via Glide's controller."""

import copy
import tempfile
import time
from pathlib import Path

if __package__:
    from .trials import SIZE, TASK, run_glide
else:
    from trials import SIZE, TASK, run_glide


FILE_FOLDERS = {
    "atlas": "reports",
    "cedar": "reports",
    "delta": "reports",
    "april": "invoices",
}
NOTE_TARGETS = ("coral", "fern", "quartz")
DOWNLOAD_TARGETS = ("lemon", "mocha", "basil")


def _route(verb, target):
    if verb == "archive" and target in FILE_FOLDERS:
        folder = FILE_FOLDERS[target]
        return (
            "files",
            ["Files", folder.title(), target.title(), "Archive"],
            ["launch-files", f"folder-{folder}", f"file-{target}", "archive-file"],
        )
    if verb == "pin" and target in NOTE_TARGETS:
        return (
            "notes",
            ["Notes", target.title(), "Pin"],
            ["launch-notes", f"note-{target}", "pin-note"],
        )
    if verb == "download" and target in DOWNLOAD_TARGETS:
        return (
            "browser",
            ["Browser", target.title(), "Save"],
            ["launch-browser", f"page-{target}", "save-download"],
        )
    raise ValueError("unsupported goal")


def _verify(verb, target, app, events, seed, before, after, downloads, steps):
    wanted = copy.deepcopy(before)
    if before["seed"] != seed or before["clicks"] or before["focus"] is not None:
        return ["initial_state"]
    if verb == "archive":
        (file,) = (file for file in wanted["files"] if file["id"] == target)
        if file["folder"] != FILE_FOLDERS[target]:
            return ["initial_state"]
        file["folder"] = "archive"
    elif verb == "pin":
        (note,) = (note for note in wanted["notes"] if note["id"] == target)
        if note["pinned"]:
            return ["initial_state"]
        note["pinned"] = True
    else:
        wanted["downloads"].append(
            {"filename": f"{target}.txt", "content": f"{target.title()} report\n"}
        )
    wanted["windows"][app].update(open=True, minimized=False)
    wanted["focus"] = app

    clicks = after["clicks"]
    errors = [
        key
        for key in wanted.keys() | after.keys()
        if key != "clicks"
        and (key not in wanted or key not in after or wanted[key] != after[key])
    ]
    if downloads != wanted["downloads"] and "downloads" not in errors:
        errors.append("downloads")
    if [click["target"] for click in clicks] != events or any(
        click["app"] != app for click in clicks
    ):
        errors.append("events")
    if len(steps) != len(events):
        errors.append("step_count")
    for step, click in zip(steps, clicks):
        call = step["calls"][-1] if step["calls"] else {}
        if (
            step["outcome"] != "delivered"
            or step["recaptures"] < 1
            or call.get("status") != "match"
            or call.get("cancelled")
            or not 85 <= (call.get("confidence") or 0) <= 100
            or call.get("point") != [click["x"], click["y"]]
        ):
            errors.append("delivery")
            break
    return sorted(errors)


def execute_goal(browser, worker, verb, target, *, seed=0, execute=False, stop=None):
    """Run a fixture route using visible words and score its receipt and downloads."""
    if not isinstance(verb, str) or not isinstance(target, str):
        raise TypeError("goal verb and target must be strings")
    app, words, events = _route(verb, target)
    if type(seed) is not int or not 0 <= seed < 4:
        raise ValueError("seed must be an integer from 0 to 3")
    if type(execute) is not bool:
        raise ValueError("execute must be a boolean")

    context = browser.new_context(
        viewport=SIZE,
        device_scale_factor=1,
        offline=True,
        accept_downloads=True,
        service_workers="block",
    )
    try:
        page = context.new_page()
        files, downloads, steps = [], [], []
        page.on("download", files.append)
        page.goto(f"{TASK.as_uri()}?seed={seed}", wait_until="load")
        before = page.evaluate("window.receipt()")
        for word in words:
            if stop is not None and stop.is_set():
                break
            step = run_glide(
                worker,
                page,
                word,
                "serial",
                execute,
                time.monotonic() + 4,
                None,
                stop=stop,
            )
            steps.append(step)
            if step["outcome"] != "delivered":
                break
        if (
            verb == "download"
            and len(steps) == len(words)
            and steps[-1]["outcome"] == "delivered"
        ):
            deadline = time.monotonic() + 0.75
            while not files and time.monotonic() < deadline:
                page.wait_for_timeout(10)
        with tempfile.TemporaryDirectory() as temporary:
            for index, file in enumerate(files):
                path = Path(temporary) / str(index)
                file.save_as(path)
                downloads.append(
                    {
                        "filename": file.suggested_filename,
                        "content": path.read_bytes().decode("utf-8", errors="replace"),
                    }
                )
        after = page.evaluate("window.receipt()")
        if stop is not None and stop.is_set():
            errors = ["stopped"]
        elif execute:
            errors = _verify(
                verb, target, app, events, seed, before, after, downloads, steps
            )
        else:
            previewed = (
                len(steps) == 1
                and steps[0]["outcome"] == "preview"
                and steps[0]["recaptures"] >= 1
            )
            errors = (
                [] if previewed and before == after and not downloads else ["preview"]
            )
        return {
            "errors": errors,
            "before": before,
            "after": after,
            "downloads": downloads,
            "steps": steps,
            "words": words,
        }
    finally:
        context.close()
