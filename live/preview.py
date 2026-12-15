"""Speculate only on bundled throwaway pages. Authorize an exact replay once."""

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path

from .agent import DESKTOP, act, open_app
from .stream import SURFACE

APPS = {"Desktop": DESKTOP, "Directory": Path(__file__).with_name("dispatch.html")}


def digest(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf8")).hexdigest()


@dataclass(frozen=True)
class Task:
    app: str
    instruction: str
    expected: str

    def __post_init__(self):
        if (
            self.app not in APPS
            or not self.expected.strip()
            or len(self.expected) > 120
        ):
            raise ValueError("Select a bundled app and enter the expected visible text")

    def reached(self, state):
        return self.expected in state["view"]


class Preview:
    def __init__(self, task, steps, final):
        self.task = task
        self.steps = tuple(steps)
        self.final = final
        self._lock = threading.Lock()
        self._used = False

    def consume(self, task):
        with self._lock:
            if self._used or self.task != task:
                self._used = True
                raise ValueError("Preview changed or used. Preview again.")
            self._used = True


def trial(browser, model, task, stop, vision, on_change=None, *, approved=None):
    if approved is not None:
        approved.consume(task)
    # Both the preview and the replay use their own disposable local instance.
    # Never run speculative steps on external pages or native desktop apps.
    page = open_app(browser, APPS[task.app])
    try:
        current_pixels = None

        def changed(png):
            nonlocal current_pixels
            current_pixels = hashlib.sha256(png).hexdigest()
            if on_change:
                on_change(png)

        pending = None
        steps = []

        def gate(name, state):
            nonlocal pending
            pending = (name, digest(state), current_pixels)
            if approved is None:
                return True
            if (
                len(steps) >= len(approved.steps)
                or approved.steps[len(steps)] != pending
            ):
                raise ValueError("The app or plan changed. Preview again.")
            return True

        def delivered(name):
            if pending is None or pending[0] != name:
                raise ValueError("Missing delivery receipt")
            steps.append(pending)

        report = act(
            page,
            model,
            task.instruction,
            task.reached,
            stop,
            gate,
            delivered=delivered,
            on_change=changed,
            replay=tuple(row[0] for row in approved.steps)
            if approved is not None
            else None,
            vision=vision if task.app == "Desktop" else None,
        )
        final_state = page.evaluate(SURFACE)
        if report["reason"] != "observed" or not task.reached(final_state):
            raise ValueError("Expected text unconfirmed. " + report["reason"])
        if stop.is_set():
            raise InterruptedError("Stopped")
        final = digest(final_state)
        if approved is not None and (
            tuple(steps) != approved.steps or final != approved.final
        ):
            raise ValueError("The result differs from the preview")
        return Preview(task, steps, final), report
    finally:
        page.context.close()
