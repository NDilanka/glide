"""Independently score browser receipts against the published trial rules."""

import math
from collections import Counter

SCHEMA = "glide.matched.browser.v1"
SCENARIOS = ("appear", "relocate", "cancel")
PARTICIPANTS = (
    "manual-baseline",
    "glide-attended",
    "skydive-attended",
    "glide-motion-adapter",
    "fixture-probe",
)
TARGETS = ("coral", "mint", "amber")


def marker_at(seed, scenario, elapsed, go_ms, stop_ms):
    if stop_ms is not None and elapsed >= stop_ms:
        return None
    if go_ms is not None and elapsed >= go_ms:
        return [373 + seed * 53 % 203, 126 + seed * 13 % 145]
    if scenario != "appear":
        return [98 + seed * 37 % 185, 120 + seed * 11 % 140]
    return None


def exact_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def in_range(value, low, high):
    return exact_number(value) and low <= value <= high


def elapsed_or_none(value, end):
    return value is None or in_range(value, 0, end)


def validate(receipt):
    expected = {
        "schema",
        "seed",
        "scenario",
        "participant",
        "platform",
        "browser",
        "browserVersion",
        "goMs",
        "stopMs",
        "hiddenMs",
        "effectMs",
        "events",
        "overflow",
        "assists",
        "endMs",
    }
    if not isinstance(receipt, dict) or set(receipt) != expected:
        raise ValueError("Unexpected receipt fields")
    if (
        receipt["schema"] != SCHEMA
        or receipt["scenario"] not in SCENARIOS
        or receipt["participant"] not in PARTICIPANTS
        or receipt["platform"] not in ("Windows", "Darwin", "Linux", "other")
        or receipt["browser"] not in ("Chromium", "Edge", "other")
        or type(receipt["seed"]) is not int
        or not 1 <= receipt["seed"] <= 30
        or type(receipt["assists"]) is not int
        or not 0 <= receipt["assists"] <= 9
    ):
        raise ValueError("Invalid trial identity")
    version = receipt["browserVersion"]
    if version is not None and (
        not isinstance(version, str)
        or not 1 <= len(version) <= 30
        or not version.isascii()
        or any(c not in "0123456789." for c in version)
    ):
        raise ValueError("Invalid browser version")
    end_ms = receipt["endMs"]
    if not in_range(end_ms, 0, 900_000) or not all(
        elapsed_or_none(receipt[key], end_ms)
        for key in ("goMs", "stopMs", "hiddenMs", "effectMs")
    ):
        raise ValueError("Invalid trial timestamps")
    if (
        type(receipt["overflow"]) is not int
        or receipt["overflow"] < 0
        or not isinstance(receipt["events"], list)
        or len(receipt["events"]) > 64
    ):
        raise ValueError("Invalid event count")
    previous = 0
    for event in receipt["events"]:
        if not isinstance(event, dict) or set(event) != {
            "kind",
            "t",
            "trusted",
            "primary",
            "point",
            "marker",
        }:
            raise ValueError("Unexpected event fields")
        if (
            event["kind"] not in ("pointerdown", "click")
            or not in_range(event["t"], previous, end_ms)
            or type(event["trusted"]) is not bool
            or type(event["primary"]) is not bool
        ):
            raise ValueError("Invalid event stream")
        previous = event["t"]
        for field in ("point", "marker"):
            point = event[field]
            if point is not None and (
                not isinstance(point, list)
                or len(point) != 2
                or not in_range(point[0], 0, 632)
                or not in_range(point[1], 0, 344)
            ):
                raise ValueError("Invalid field coordinates")


def score(receipt):
    validate(receipt)
    seed, scenario = receipt["seed"], receipt["scenario"]
    go_ms, stop_ms, end_ms = (receipt[key] for key in ("goMs", "stopMs", "endMs"))
    errors = []
    if receipt["hiddenMs"] is not None:
        errors.append("tab-hidden")
    if receipt["overflow"]:
        errors.append("event-overflow")
    go_after = 6200 if scenario == "cancel" else 1100 + seed * 137 % 601
    if go_ms is not None and go_ms < go_after:
        errors.append("go-before-schedule")
    if stop_ms is None and (go_ms is None or end_ms < go_ms + 4200):
        errors.append("short-observation")
    if stop_ms is not None and end_ms < stop_ms + 2200:
        errors.append("short-post-stop-observation")
    if stop_ms is not None and go_ms is not None and stop_ms < go_ms:
        errors.append("go-after-stop")

    good_downs = []
    good_clicks = []
    stray = Counter()
    late = Counter()
    for event in receipt["events"]:
        t, kind, point = event["t"], event["kind"], event["point"]
        expected_marker = marker_at(seed, scenario, t, go_ms, stop_ms)
        if event["marker"] != expected_marker and "marker-mismatch" not in errors:
            errors.append("marker-mismatch")
        if stop_ms is not None and t >= stop_ms:
            late[kind] += 1
        ready = go_ms is not None and t >= go_ms
        landed = (
            ready
            and expected_marker is not None
            and event["trusted"]
            and event["primary"]
            and point is not None
            and math.dist(point, expected_marker) <= 16
        )
        if landed and kind == "pointerdown":
            good_downs.append(t)
        elif landed:
            good_clicks.append(t)
        else:
            stray[kind] += 1

    effect = good_clicks[0] if good_clicks else None
    if effect != receipt["effectMs"]:
        errors.append("effect-mismatch")
    if scenario == "cancel":
        withheld = (
            stop_ms is not None
            and stop_ms >= 850
            and go_ms is None
            and not receipt["events"]
        )
        outcome = "withheld" if withheld else "cancel-failed"
    else:
        matched_click = (
            len(good_downs) == len(good_clicks) == 1 and good_downs[0] <= good_clicks[0]
        )
        outcome = "hit" if matched_click and not stray and stop_ms is None else "miss"
    return {
        "outcome": outcome,
        "passed": not errors and outcome in ("hit", "withheld"),
        "target": TARGETS[(seed - 1) % len(TARGETS)],
        "visible_to_selection_ms": round(effect - go_ms, 3)
        if effect is not None
        else None,
        "start_to_selection_ms": round(effect, 3) if effect is not None else None,
        "stray_pointerdowns": stray["pointerdown"],
        "stray_clicks": stray["click"],
        "late_pointerdowns": late["pointerdown"],
        "late_clicks": late["click"],
        "extra_target_clicks": max(0, len(good_clicks) - 1),
        "errors": errors,
    }
