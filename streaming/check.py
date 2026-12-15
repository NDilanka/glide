"""Exercise the stream gate on a disposable, offline desktop and replay its evidence."""

import argparse
import copy
import json
import platform
import secrets
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from .gate import DEFAULT_APPROVAL, Command, Decision, Gate, Rejected, decide, decode

CASES = {
    "complete": "end",
    "cancel": "cancelled",
    "stale": "stale",
    "malformed": "malformed",
    "wrong-label": "scope",
    "wrong-order": "order",
    "unexpected-focus": "policy",
}
STAGES = ("arrival", "decoded", "decided", "authorized", "delivered", "verified")


def frames(session, case):
    # A pull source cannot produce the next frame until the previous one returns.
    for index, label in enumerate((*DEFAULT_APPROVAL.route, "")):
        data = {
            "session": session,
            "seq": index,
            "op": "click_label" if label else "end",
            "label": label,
        }
        if index == 1:
            if case == "stale":
                data["session"] = "expired"
            if case == "wrong-label":
                data["label"] = "Coral"
            if case == "wrong-order":
                data["seq"] = 0
        raw = json.dumps(data).encode("ascii") + b"\n"
        if index == 1 and case == "malformed":
            raw = raw[:-2] + b' ,"seq":1}\n'
        yield time.monotonic_ns(), raw


class TimedSurface:
    def __init__(self, page, cancel_on_recapture, stop):
        self.page = page
        self.stop = stop
        self.cancel_on_recapture = cancel_on_recapture
        self.screenshots = []
        self.mouse = self
        self.dispatch = None

    def screenshot(self, **kwargs):
        start = time.monotonic_ns()
        png = self.page.screenshot(**kwargs)
        self.screenshots.append([start, time.monotonic_ns()])
        if self.cancel_on_recapture and len(self.screenshots) == 2:
            self.stop.set()
        return png

    def click(self, x, y):
        start = time.monotonic_ns()
        self.page.mouse.click(x, y)
        self.dispatch = [start, time.monotonic_ns()]


def classify(args, snapshot, index, approval):
    state = {
        "expected": {
            "history": list(approval.events[:index]),
            "focus": "notes" if index else None,
        },
        "observed": {
            "history": [c["target"] for c in snapshot["clicks"]],
            "focus": snapshot["focus"],
        },
    }
    result = subprocess.run(
        [
            str(args.llm_python),
            "-I",
            "-B",
            str(Path(__file__).with_name("classifier.py")),
            str(args.gguf),
        ],
        input=json.dumps(state) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=45,
    )
    return Decision(json.loads(result.stdout))


def run_case(browser, worker, args, case, *, source=frames, approval=DEFAULT_APPROVAL):
    from sim.trials import SIZE, TASK, run_glide

    context = browser.new_context(
        viewport=SIZE, device_scale_factor=1, offline=True, service_workers="block"
    )
    try:
        page = context.new_page()
        page.goto(TASK.as_uri() + "?seed=0")
        page.evaluate("""() => {
            let start;
            window.glideClickMs = [];
            window.addEventListener("click", () => { start = performance.now(); }, true);
            window.addEventListener("click", () => window.glideClickMs.push(performance.now() - start));
        }""")
        if case == "unexpected-focus":
            # Independent fixture stimulus via the same OCR controller.
            setup = run_glide(
                worker, page, "Files", "serial", True, time.monotonic() + 4, None
            )
            if setup["outcome"] != "delivered":
                raise RuntimeError("focus stimulus failed")
        before = page.evaluate("window.receipt()")
        start = time.monotonic_ns()
        stop = threading.Event()
        gate = Gate(secrets.token_hex(8), stop, time.monotonic() + 120, approval)
        record = {
            "case": case,
            "session": gate.session,
            "before": before,
            "frames": [],
            "terminal": "incomplete",
        }
        if source is not frames:
            record["origin_ns"] = start
        for sent, raw in source(gate.session, case):
            stamp = lambda: (time.monotonic_ns() - start) // 1000
            times = {"arrival": stamp()}
            row = {
                "sent_us": (sent - start) // 1000,
                "wire": raw.decode("ascii"),
                "at_us": times,
            }
            record["frames"].append(row)
            try:
                cmd = decode(raw)
                times["decoded"] = stamp()
                snap = page.evaluate("window.receipt()")
                observe_done = stamp()
                row["rule"] = rule = decide(snap, gate.index, approval).value
                decision = Decision(rule)
                if (
                    args.gguf
                    and (case in ("complete", "unexpected-focus"))
                    and cmd.op != "end"
                ):
                    row["model"] = classify(args, snap, gate.index, approval).value
                    if row["model"] != "proceed":
                        decision = Decision.HOLD
                times["decided"] = stamp()
                row["observation_us"] = observe_done - times["decoded"]
                row["decision_us"] = times["decided"] - observe_done
                label = gate.authorize(cmd, decision)
                times["authorized"] = stamp()
                if label is None:
                    record["terminal"] = "end"
                    break
                surface = TimedSurface(page, case == "cancel" and gate.index == 1, stop)
                row["controller"] = run_glide(
                    worker,
                    surface,
                    label,
                    "serial",
                    True,
                    min(time.monotonic() + 4, gate.until),
                    None,
                    stop=stop,
                )
                times["delivered"] = stamp()
                row["cost_us"] = {
                    "capture": sum((b - a) // 1000 for a, b in surface.screenshots),
                    "source_to_arrival": times["arrival"] - row["sent_us"],
                    "dispatch_roundtrip": (surface.dispatch[1] - surface.dispatch[0])
                    // 1000
                    if surface.dispatch
                    else None,
                }
                fresh = page.evaluate("window.receipt()")
                times["verified"] = stamp()
                row["cost_us"]["feedback_read"] = times["verified"] - times["delivered"]
                row["cost_us"]["app_event"] = (
                    round(page.evaluate("window.glideClickMs.at(-1)") * 1000)
                    if surface.dispatch
                    else None
                )
                gate.acknowledge(
                    row["controller"]["outcome"] == "delivered"
                    and decide(fresh, gate.index + 1, approval) == Decision.PROCEED
                )
            except Rejected as exc:
                gate.closed = True
                record["terminal"] = str(exc)
                break
        record["after"] = page.evaluate("window.receipt()")
        return record
    finally:
        context.close()


def _replay(report, *, cases=CASES, asynchronous=False, approvals=None):
    """Check results using final application state, input records and controller coordinates."""
    errors = []
    if report["version"] != 1 or [r["case"] for r in report["runs"]] != list(cases):
        return ["case coverage"]
    for run in report["runs"]:
        case, rows = run["case"], run["frames"]
        approval = DEFAULT_APPROVAL if approvals is None else approvals[case]
        expected = cases[case]
        count = len(approval.route) if expected == "end" else int(case != "unexpected-focus")
        wanted = copy.deepcopy(run["before"])
        actual = run["after"]
        if count:
            wanted["windows"]["notes"].update(open=True, minimized=False)
            wanted["focus"] = "notes"
        if expected == "end":
            note = next(n for n in wanted["notes"] if n["id"] == approval.note_id)
            if note["pinned"]:
                errors.append(case + ": already pinned")
            note["pinned"] = True
        observed = actual["clicks"][len(wanted["clicks"]) :]
        if [x["target"] for x in observed] != list(approval.events[:count]) or actual["clicks"][
            : len(wanted["clicks"])
        ] != wanted["clicks"]:
            errors.append(case + ": events")
        wanted["clicks"] = actual["clicks"]
        if wanted != actual or run["terminal"] != expected or len(rows) != count + 1:
            errors.append(case + ": state or terminal")
            continue
        last = 0
        for i, row in enumerate(rows):
            times = row["at_us"]
            if (
                list(times) != list(STAGES[: len(times)])
                or list(times.values()) != sorted(times.values())
                or not 0 <= row["sent_us"] <= times["arrival"]
                or last > times["arrival"]
                or (not asynchronous and last > row["sent_us"])
            ):
                errors.append(case + ": timing")
            last = max(times.values())
            if i < count:
                cmd = Command(i, run["session"], "click_label", approval.route[i])
                step = row["controller"]
                call = step["calls"][-1]
                if (
                    decode(row["wire"].encode("ascii")) != cmd
                    or list(times) != list(STAGES)
                    or row["rule"] != "proceed"
                    or row.get("model", "proceed") != "proceed"
                    or (report["gguf"] and case == "complete" and "model" not in row)
                    or step["outcome"] != "delivered"
                    or step["recaptures"] < 1
                    or call["status"] != "match"
                    or call["cancelled"]
                    or not 85 <= call["confidence"] <= 100
                    or i >= len(observed)
                    or observed[i]["app"] != "notes"
                    or call["point"] != [observed[i]["x"], observed[i]["y"]]
                ):
                    errors.append(case + ": controller or authorization")
        terminal = rows[-1]
        gate = Gate(run["session"], threading.Event(), time.monotonic() + 1, approval)
        gate.index = count
        try:
            cmd = decode(terminal["wire"].encode("ascii"))
            rule = decide(actual, count, approval)
            if terminal["rule"] != rule.value:
                errors.append(case + ": decision")
            label = gate.authorize(cmd, rule)
            if label is None:
                computed = "end"
            elif (
                case == "cancel"
                and terminal["controller"]["outcome"] == "stopped"
                and terminal["controller"]["recaptures"] >= 1
                and terminal["cost_us"]["dispatch_roundtrip"] is None
            ):
                computed = "cancelled"
            else:
                computed = "unexpected action"
        except Rejected as exc:
            computed = str(exc)
        if computed != run["terminal"]:
            errors.append(case + ": terminal replay")
    return errors


def replay(report):
    try:
        return _replay(report)
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        StopIteration,
        AttributeError,
    ) as exc:
        return [f"incomplete or invalid receipt ({type(exc).__name__}: {exc})"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true")
    group.add_argument("--replay", type=Path)
    parser.add_argument("--tessdata", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--llm-python", type=Path)
    args = parser.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_text(encoding="utf-8"))
    else:
        if not args.tessdata or bool(args.gguf) != bool(args.llm_python):
            parser.error("supply --tessdata and pair --gguf with --llm-python")
        from sim.trials import controller, sync_playwright

        with (
            sync_playwright() as p,
            controller(SimpleNamespace(warm_ocr=args.tessdata, vlm=None)) as worker,
        ):
            browser = p.chromium.launch(
                channel="msedge" if args.edge else None, args=["--disable-gpu"]
            )
            try:
                report = {
                    "version": 1,
                    "host": platform.system(),
                    "browser": browser.version,
                    "gguf": bool(args.gguf),
                    "runs": [run_case(browser, worker, args, case) for case in CASES],
                }
            finally:
                browser.close()
    errors = replay(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "errors": errors,
                "cases": {r["case"]: r["terminal"] for r in report["runs"]},
            }
        )
    )
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
