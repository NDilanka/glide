"""Plan one visible action at a time in a disposable offline browser."""

import re
import time
from pathlib import Path
from weakref import WeakKeyDictionary

from .stream import SURFACE, Stream

_COPIES = WeakKeyDictionary()

DESKTOP = Path(__file__).resolve().parents[1] / "sim" / "desktop.html"
MAX_RECOVERY_ATTEMPTS = 2
PREVIEW_CHURN = "The preview stopped after repeated view changes."


def open_app(browser, html=DESKTOP, seed=0):
    source = html.read_bytes()
    page = _disposable(browser, source, seed)
    _COPIES[page] = (source, seed)
    return page


def _disposable(browser, source, seed):
    context = browser.new_context(
        viewport={"width": 900, "height": 600},
        accept_downloads=True,
        service_workers="block",
        offline=True,
    )
    url = f"https://glide.invalid/?seed={seed}"

    def route(request):
        if request.request.url == url:
            request.fulfill(
                body=source,
                content_type="text/html; charset=utf-8",
                headers={
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'"
                },
            )
        else:
            request.abort()

    context.route("**/*", route)
    page = context.new_page()
    page.set_default_timeout(4000)
    page.goto(url)
    return page


def options(state, task, history, *, allow_scroll=True):
    values = re.findall(r'["“]([^"”\n]{1,120})["”]', task)
    result = {}
    controls = state["controls"]
    for i, control in enumerate(controls):
        label = control["label"]
        kind = control["kind"]
        if label in {"Close", "Minimize", "Show desktop"} or (
            kind == "scroll" and not allow_scroll
        ):
            continue
        # Prefer unique text controls over icon-only shortcuts with the same label.
        if not control["text"] and any(
            c["text"] and c["label"] == label for c in controls
        ):
            continue
        if kind == "fill":
            candidates = [
                (f"Type {v} into {label}", v) for v in values if v != control["value"]
            ]
        elif kind == "select":
            candidates = [
                (f"Select {v} in {label}", v)
                for v in control["choices"]
                if v.casefold() in task.casefold() and v != control["value"]
            ]
        else:
            candidates = [(label, "")]
        for name, value in candidates:
            if (name in history and kind != "scroll") or name == "Stop":
                continue
            result[name] = None if name in result else (i, value)
    return {k: v for k, v in result.items() if v is not None}


def lookahead(page, task, history, choices, candidates, stop):
    """Branch only on locally constructed offline apps. No state/permission reuse."""
    if page not in _COPIES or len(candidates) > 6 or len(history) > 3:
        return {}
    source, seed = _COPIES[page]
    results = {}
    for action in candidates:
        if stop.is_set():
            raise InterruptedError("Stopped")
        clone = _disposable(page.context.browser, source, seed)
        try:
            observed = clone.evaluate(SURFACE)
            for index, step in enumerate([*history, action]):
                if stop.is_set():
                    raise InterruptedError("Stopped")
                mapping = options(observed, task, history[:index])
                if step not in mapping:
                    break
                target, value = mapping[step]
                if not clone.evaluate(
                    SURFACE, {"state": observed, "index": target, "value": value}
                ):
                    break
                clone.wait_for_timeout(40)
                observed = clone.evaluate(SURFACE)
            else:
                exposed = [
                    label
                    for label in options(observed, task, history + [action])
                    if label not in choices
                ]
                results[action] = exposed[:6] or observed["view"][-90:]
        finally:
            clone.context.close()
    return results


def shortlist(choices, task, state):
    """Prefer direct references and concrete inputs over exploring another app."""
    words = re.findall(r"[a-z0-9]+", task.casefold())
    for word, equivalent in (("download", "save"), ("fetch", "save")):
        if word in words:
            words.append(equivalent)

    def score(name):
        if choices[name][1]:
            return 6 if name.startswith("Type ") else 5
        tokens = re.findall(r"[a-z0-9]+", name.casefold())
        if not tokens:
            return 0
        if all(t in words for t in tokens):
            return (
                2
                if name.casefold() in {"save", "archive", "pin", "submit", "apply"}
                else 4
            )
        return (
            3
            if all(t.rstrip("s") in {w.rstrip("s") for w in words} for t in tokens)
            else 0
        )

    rank = max(map(score, choices))
    if rank:
        return [name for name in choices if score(name) == rank], rank
    # Search forward by revealing the next overlapping viewport. Once we
    # reach the bottom, leave weak visible choices to the planner.
    scroll = {
        name
        for name, (index, _) in choices.items()
        if state["controls"][index]["kind"] == "scroll"
    }
    if "Scroll down" in scroll:
        return ["Scroll down"], 1
    return [name for name in choices if name not in scroll], 0


def act(
    page,
    model,
    task,
    goal,
    stop,
    approve,
    *,
    after_send=None,
    max_actions=10,
    vision=None,
    delivered=None,
    on_change=None,
    replay=None,
):
    if not task.strip() or len(task) > 400 or not goal:
        raise ValueError("Provide a task and independent outcome check")
    stream = Stream(page, stop, vision, on_change)
    actions = []
    start = time.monotonic()
    reason = "budget"
    decisions = branches = 0
    recovery_attempts = 0
    disposable = page in _COPIES
    can_recover = replay is None and disposable

    def recover():
        nonlocal reason, recovery_attempts
        stream.guard()
        if replay is not None:
            raise ValueError("View changed after approval. Preview again.")
        if not can_recover:
            reason = "The view changed."
            return False
        if recovery_attempts >= MAX_RECOVERY_ATTEMPTS:
            reason = PREVIEW_CHURN
            return False
        recovery_attempts += 1
        return True

    for _ in range(max_actions + 6):
        state = stream.capture()
        stream.guard()
        reached = goal(state)
        stream.guard()
        if reached:
            reason = "observed" if actions else "already satisfied"
            break
        if re.search(r"\bLoading\b", state["view"]):
            page.wait_for_timeout(100)
            continue
        if len(actions) >= max_actions:
            break
        # Wait for layout and paint to agree before proposing a step. Chromium
        # can finish the DOM mutation a frame before it draws the new view.
        version = stream.generation
        if stream.capture() != state or stream.generation != version:
            if replay is not None:
                raise ValueError("View changed after approval. Preview again.")
            if not can_recover:
                reason = "The view changed."
                break
            reason = PREVIEW_CHURN
            continue
        stream.guard()
        reason = "budget"
        choices = options(state, task, actions, allow_scroll=disposable)
        if not choices or len(choices) > 35:
            if replay is not None:
                raise ValueError("The approved step is unavailable. Preview again.")
            reason = "no safe choice"
            break
        ranked, rank = shortlist(choices, task, state)
        if not ranked and replay is None:
            reason = "no safe choice"
            break
        request = {
            "task": task,
            "history": actions.copy(),
            "options": ranked,
        }
        # Never spend a generation on a forced singleton. Literal shortcuts are
        # proposals only and still need fresh observation and local confirmation.
        if replay is not None:
            step = len(actions)
            if step >= len(replay):
                raise ValueError("No further approved steps")
            name = replay[step]
            if name not in ranked:
                raise ValueError("The approved step is unavailable. Preview again.")
        elif len(ranked) == 1 and rank > 0:
            name = ranked[0]
        else:
            if not rank:
                forecasts = lookahead(page, task, actions, choices, ranked, stop)
                branches += len(forecasts)
                if forecasts:
                    request["predicted results"] = forecasts
            if recovery_attempts:
                request["visible text"] = state["view"][:600]
            stream.guard()
            decisions += 1
            name = stream.predict(
                model, request, after_send if decisions == 1 else None
            )
        if name is None:
            if recover():
                continue
            break
        if name == "Stop":
            reason = "planner stopped"
            break
        if name not in ranked:
            raise ValueError("Unexpected model response")
        index, value = choices[name]
        stream.guard()
        available = page.evaluate(
            SURFACE, {"state": state, "index": index, "value": value, "checkOnly": True}
        )
        stream.guard()
        if available == "ambiguous":
            if replay is not None:
                raise ValueError("The approved step is ambiguous. Preview again.")
            reason = "ambiguous control"
            break
        if not available:
            stream.discards += 1
            if recover():
                continue
            break
        try:
            approved = approve(name, state)
        finally:
            stream.guard()
        if approved is not True:
            reason = "declined"
            break
        if stream.commit(state, index, value):
            actions.append(name)
            if delivered:
                delivered(name)
            stream.guard()
            page.wait_for_timeout(70)
        elif not recover():
            break
    stream.guard()
    return {
        "actions": actions,
        "reason": reason,
        "model_decisions": decisions,
        "shadow_branches": branches,
        "ocr_checks": stream.verified,
        "captures": stream.frames,
        "changes": stream.changes,
        "while_planning": stream.overlap,
        "discarded": stream.discards,
        "recovery_attempts": recovery_attempts,
        "elapsed_ms": round((time.monotonic() - start) * 1000),
    }
