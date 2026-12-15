"""Local execution boundary for reviewed, single-use plans."""

import copy
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

from planner import CATALOG, Refuse, validate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import sync_playwright

from office.lo import run_office
from sim.goals import execute_goal
from sim.trials import controller


def _child(command, request, stop, timeout, *, office=False, env=None):
    # Never pass instruction text as command-line arguments or shell code.
    if stop.is_set():
        raise InterruptedError("Stopped")
    with subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        response = queue.Queue()

        def reader():
            try:
                response.put(child.stdout.readline(80001))
            except OSError:
                response.put(b"")

        threading.Thread(target=reader, daemon=True).start()
        try:
            if stop.is_set() and not office:
                raise InterruptedError("Stopped")
            child.stdin.write(json.dumps(request).encode("ascii") + b"\n")
            child.stdin.flush()
            deadline = time.monotonic() + timeout
            while True:
                if stop.is_set() and not office:
                    raise InterruptedError("Stopped")
                if stop.is_set() and not child.stdin.closed:
                    child.stdin.close()
                if time.monotonic() > deadline:
                    raise TimeoutError("Local worker timed out")
                try:
                    raw = response.get(timeout=0.05)
                    break
                except queue.Empty:
                    continue
            if not raw or len(raw) > 80000:
                raise RuntimeError("Local worker did not return a valid result")
            return json.loads(raw)
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=4 if office else 0.6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def validate_plan(actions):
    if not isinstance(actions, list) or not 1 <= len(actions) <= 4:
        raise Refuse("Expected one to four actions")
    for i, action in enumerate(actions):
        validate(action)
        if action in actions[:i]:
            raise Refuse("Duplicate operation")


def propose(text, model, planner_python, stop, *, provider_args=None, fallback_model=None, omit_provider_key=False):
    if fallback_model is not None and not provider_args:
        raise ValueError("A local fallback requires a chat provider")
    worker = [
        str(Path(planner_python).absolute()),
        "-I",
        str(ROOT / "language/planner.py"),
    ]
    args = list(provider_args) if provider_args else ["--model", str(Path(model).resolve())]
    if fallback_model is not None:
        args.append("--report-transport")
    options = {}
    if omit_provider_key:
        env = os.environ.copy()
        env.pop("GLIDE_OPENAI_API_KEY", None)
        options["env"] = env
    response = _child([*worker, *args], text, stop, 120, **options)
    if stop.is_set():
        raise InterruptedError("Stopped")
    if (
        fallback_model is not None
        and isinstance(response, dict)
        and set(response) == {"transport_unavailable"}
        and isinstance(response["transport_unavailable"], str)
    ):
        print("Chat connection unavailable. Planning locally.", file=sys.stderr)
        args = ["--model", str(Path(fallback_model).resolve()), "--require-explicit-action"]
        response = _child([*worker, *args], text, stop, 120)
    if stop.is_set():
        raise InterruptedError("Stopped")
    return checked_proposal(response)


def checked_proposal(response):
    if not isinstance(response, dict) or set(response) != {"actions", "clarify"}:
        raise Refuse("Malformed plan")
    if response["actions"] == [] and isinstance(response["clarify"], str):
        return response
    if response["clarify"] is not None:
        raise Refuse("Ambiguous plan")
    validate_plan(response["actions"])
    return response


def _office(action, stop, output_dir):
    destination = None
    if output_dir is not None:
        base = Path(output_dir).resolve()
        base.mkdir(parents=True, exist_ok=True)
        destination = base / ("Glide-" + uuid.uuid4().hex[:12])
    if os.name == "nt":
        if action["verb"] == "heading":
            from native.word_heading import work

            row = {"app": "writer", "backend": "Microsoft Word COM", "errors": [], "verified": False}
            try:
                result = work("apply", action["title"], action["text"], destination, stop=stop)
                if "artifact" in result:
                    row["artifact"] = result["artifact"]
                row.update(verified=True, readback={"title": action["title"], "text": action["text"], "level": 1})
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
                row["errors"].append("Stopped." if stop.is_set() else "Could not verify the heading. Check that Word is installed and closed.")
            return row
        if action["verb"] == "write":
            from office.native_word import run_word

            return run_word(action["text"], stop, destination)
        return _child(
            [
                "wsl.exe",
                "--cd",
                str(ROOT),
                "--exec",
                "python3",
                "-I",
                "office/wsl_bridge.py",
            ],
            {
                "action": action,
                "destination": str(destination) if destination else None,
            },
            stop,
            70,
            office=True,
        )
    return run_office(action, execute=True, stop=stop, output_dir=destination)


def execute_plan(actions, *, warm_ocr, edge, stop, output_dir, seed=0):
    approved = copy.deepcopy(actions)
    # Check *all* steps before opening any browser or starting any application.
    validate_plan(approved)
    results = []
    with ExitStack() as stack:
        browser = None
        for action in approved:
            if stop.is_set():
                break
            if action["verb"] in CATALOG:
                if browser is None:
                    pw = stack.enter_context(sync_playwright())
                    worker = stack.enter_context(
                        controller(SimpleNamespace(warm_ocr=warm_ocr, vlm=None))
                    )
                    browser = pw.chromium.launch(
                        channel="msedge" if edge else None,
                        headless=True,
                        args=["--disable-gpu"],
                    )
                    stack.callback(browser.close)
                if stop.is_set():
                    break
                row = execute_goal(
                    browser,
                    worker,
                    action["verb"],
                    action["target"],
                    seed=seed,
                    execute=True,
                    stop=stop,
                )
                row["verified"] = not row["errors"]
            else:
                row = _office(action, stop, output_dir)
            results.append(row)
            if row.get("verified") is not True or row.get("errors") != []:
                break
    return results
