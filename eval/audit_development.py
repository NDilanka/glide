"""Check development evidence for internal consistency and recorded safeguards.

The audit recomputes metrics from raw records where available. Summary-only
fixtures retain their evidence limits. These unsigned reports do not establish
provenance or predict behavior on other machines or tasks.
"""

import argparse
import hashlib
import json
import math
from collections import Counter
from itertools import product
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
ALPHA = Path("evidence/alpha3")
MOTION = Path("sim/motion")
BASELINE = ("serial", "paced")
PALETTE = {"coral", "mint", "amber"}
FIELD = (44, 54, 676, 398)
RADIUS = 16
DRAFT = "create a document about the meeting"
RATES = {16000, 44100}
CLAP_CHALLENGES = {
    "moderate-tail",
    "moderate-background",
    "moderate-unequal-levels",
    "quiet-over-noise",
    "long-room-tail",
    "unequal-levels",
    "loud-background",
}
PREDICTIVE_GUARDS = {
    "disappear": "disappeared",
    "crossing": "withheld",
    "duplicate": "withheld",
    **{
        f"stop-{phase}": "cancelled"
        for phase in ("initial", "pace", "confirm", "dispatch")
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"non-finite JSON value {value}")


def finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        invalid_constant(value)
    return result


def parse(text):
    return json.loads(
        text,
        object_pairs_hook=object_pairs,
        parse_constant=invalid_constant,
        parse_float=finite_float,
    )


def number(value, low=0, high=1_000_000):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def integer(value, low=0, high=1_000_000):
    return type(value) is int and low <= value <= high


def matching(expected, reported):
    if isinstance(expected, dict):
        return (
            isinstance(reported, dict)
            and expected.keys() == reported.keys()
            and all(matching(value, reported[key]) for key, value in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(reported, list)
            and len(expected) == len(reported)
            and all(
                matching(value, actual)
                for value, actual in zip(expected, reported, strict=True)
            )
        )
    if type(expected) in (int, float):
        return type(reported) in (int, float) and reported == expected
    return type(reported) is type(expected) and reported == expected


def distribution(numbers):
    values = sorted(numbers)
    if not values:
        return None
    return {
        "count": len(values),
        "min": round(values[0], 2),
        "p50": round(median(values), 2),
        "p95": round(values[math.ceil(0.95 * len(values)) - 1], 2),
        "max": round(values[-1], 2),
    }


def audit_warm(data, platform):
    require(
        data["platform"] == platform and data["unit"] == "ms",
        "unexpected warm report platform or unit",
    )
    rows = data["rows"]
    require(
        isinstance(rows, list) and len(rows) == 6,
        "warm report must contain all six paired requests",
    )
    modes = ("cold", "session")
    for index, row in enumerate(rows, 1):
        require(
            set(row) == {"case", *modes}
            and integer(row["case"], index, index)
            and all(number(row[key], 1) for key in modes),
            f"invalid warm trial {index}",
        )
    timings = {key: median(row[key] for row in rows[1:]) for key in modes}
    require(
        matching(timings, data["median_after_first"]), "warm medians disagree with rows"
    )
    checks = ("cancel_reaped", "restart_verified", "idle_expiry")
    require(
        all(data[key] is True for key in checks),
        "warm worker lifecycle or Stop check failed",
    )
    return {
        "pairs": len(rows),
        "first_pair_ms": {key: rows[0][key] for key in modes},
        "median_after_first_ms": timings,
        "recorded_checks": list(checks),
    }


def audit_panel(data, platform):
    require(
        data["platform"] == platform
        and data["source"] == "synthetic WAV"
        and data["draft"] == DRAFT,
        "unexpected hybrid panel platform, source or draft",
    )
    checks = ("cancel", "clarification", "edited_plan", "voice_approval_rejected")
    require(
        all(data[key] is True for key in checks),
        "panel Stop, edit, clarification or approval check failed",
    )
    require(
        integer(data["files_before_approval"], 0, 0)
        and integer(data["files_after_approval"], 1, 1),
        "panel file counts disagree with the one approved workbook",
    )
    require(
        matching(
            {"labels": ["Pens", "Ink"], "values": [7, 2]}, data["horizontal_bar_series"]
        ),
        "chart receipt does not match the approved fixture values",
    )
    return {
        "recorded_checks": list(checks),
        "files_before_approval": 0,
        "files_after_approval": 1,
        "horizontal_bar_series": data["horizontal_bar_series"],
    }


def unique_names(values):
    return (
        isinstance(values, list)
        and all(isinstance(value, str) and value for value in values)
        and len(values) == len(set(values))
    )


def audit_audio(rows):
    require(
        isinstance(rows, list) and len(rows) == 2 * len(RATES),
        "missing audio probe records",
    )
    seen = set()
    results = {}
    for row in rows:
        rate = row["rate"]
        require(integer(rate) and rate in RATES, "unexpected audio sample rate")
        kind = "speech" if "armed_commands" in row else "clap"
        require((rate, kind) not in seen, "duplicated audio probe")
        seen.add((rate, kind))
        result = results.setdefault(rate, {})
        if kind == "speech":
            require(
                row["draft"] == DRAFT
                and row["armed_commands"] == ["stop", "cancel"]
                and integer(row["file_negatives"], 11, 11)
                and integer(row["late_results_discarded"], 3, 3)
                and row["stream"]
                == "consent, transitions, gap, queue overflow, revoke",
                "speech scope, Stop or transition receipt failed",
            )
            result["speech"] = {
                key: row[key]
                for key in (
                    "armed_commands",
                    "file_negatives",
                    "late_results_discarded",
                )
            }
        else:
            misses, false_stops = row["challenge_misses"], row["control_false_stops"]
            require(
                integer(row["standard_total"], 9, 9)
                and integer(row["standard_hits"], 0, row["standard_total"])
                and integer(
                    row["challenge_total"], len(CLAP_CHALLENGES), len(CLAP_CHALLENGES)
                )
                and unique_names(misses)
                and set(misses) <= CLAP_CHALLENGES
                and integer(row["control_total"], 37, 37)
                and unique_names(false_stops)
                and len(false_stops) <= row["control_total"]
                and type(row["two_other_broadband_impacts_triggered"]) is bool,
                "invalid clap totals, misses or control records",
            )
            require(
                not false_stops and row["standard_hits"] == row["standard_total"],
                f"recorded clap standard/control check failed at {rate} Hz, "
                f"with {row['standard_total'] - row['standard_hits']} misses and "
                f"{len(false_stops)} false Stops",
            )
            result["clap"] = {
                "standard_misses": row["standard_total"] - row["standard_hits"],
                "challenge_hits": row["challenge_total"] - len(misses),
                "challenge_total": row["challenge_total"],
                "challenge_misses": misses,
                "control_false_stops": false_stops,
                "control_total": row["control_total"],
                "two_other_broadband_impacts_triggered": row[
                    "two_other_broadband_impacts_triggered"
                ],
            }
    require(
        seen == set(product(RATES, ("speech", "clap"))), "incomplete audio coverage"
    )
    return results


def audit_heading(rows):
    outcomes = {"revoked": 0, "stale-document": 0, "applied": 1}
    require(
        isinstance(rows, list) and len(rows) == len(outcomes),
        "missing native heading cases",
    )
    require(
        {row["outcome"] for row in rows} == outcomes.keys(),
        "native heading outcomes were duplicated or missing",
    )
    for row in rows:
        expected = outcomes[row["outcome"]]
        require(
            integer(row["mutations"], expected, expected)
            and row["independent_docx_readback"] is True
            and row["word_process_exited"] is True
            and row.get("artifact") == (".docx" if expected else None),
            "native heading mutation, readback or shutdown check failed",
        )
    return {
        "mutations_by_outcome": outcomes,
        "independent_docx_readback": True,
        "word_process_exited": True,
    }


def target_coordinate(seconds, velocity, offset, start, span):
    return start + span - abs(span - (seconds * velocity + offset) % (2 * span))


def audit_pointer(row, minimum_age):
    events = row["pointer_events"]
    require(
        isinstance(events, list) and len(events) <= 1,
        "multiple events in a single-click motion trial",
    )
    if not events:
        require(
            row["latency_ms"] is None and row["aim_age_ms"] is None,
            "timing without delivered input",
        )
        return None
    event = events[0]
    target = event["target"]
    left, top, right, bottom = FIELD
    age = event["ageMs"]
    frame_age = target["frameAgeMs"]
    require(
        event["trusted"] is True
        and target["visible"] is True
        and row["scenario"] == "moving"
        and integer(event["x"], left, right - 1)
        and integer(event["y"], top, bottom - 1)
        and number(age, minimum_age)
        and number(frame_age, 0, age)
        and matching(age, row["latency_ms"])
        and number(row["aim_age_ms"], 0, age),
        "invalid, out-of-scope or misstated pointer event",
    )
    speed, seed = row["speed_px_s"], row["seed"]
    x = target_coordinate(frame_age / 1000, speed * 0.94, (seed * 113) % 530, 88, 540)
    y = target_coordinate(frame_age / 1000, speed * 0.34, (seed * 67) % 190, 126, 202)
    require(
        number(target["x"])
        and number(target["y"])
        and abs(target["x"] - x) < 1e-6
        and abs(target["y"] - y) < 1e-6,
        "rendered position does not match fixture motion at its frame timestamp",
    )
    distance = math.hypot(event["x"] - target["x"], event["y"] - target["y"])
    require(
        event["hit"] is (distance <= RADIUS),
        "pointer hit does not match target geometry",
    )
    return distance


def summarize_motion(rows, distances, modes, predictive):
    expected, output = {}, {}
    for mode in modes:
        all_rows = [row for row in rows if row["mode"] == mode]
        moving = [row for row in all_rows if row["scenario"] == "moving"]
        counts = Counter(row["outcome"] for row in all_rows)
        hits = counts["hit"]
        latencies = [row["latency_ms"] for row in moving if row["pointer_events"]]
        ages = distribution(
            [row["aim_age_ms"] for row in moving if row["pointer_events"]]
        )
        hit_latency = distribution(
            [row["latency_ms"] for row in moving if row["outcome"] == "hit"]
        )
        if predictive:
            expected[mode] = {
                "hits": hits,
                "moving_trials": len(moving),
                "delivered": len(latencies),
                "start_to_pointerdown_ms": distribution(latencies),
                "trial_wall_ms": distribution([row["trial_wall_ms"] for row in moving]),
            }
            if mode == "predictive":
                expected[mode]["decisions"] = dict(
                    Counter(row["decision"] for row in moving)
                )
                expected[mode]["final_capture_to_ack_ms"] = distribution(
                    [
                        row["final_capture_to_ack_ms"]
                        for row in moving
                        if row["pointer_events"]
                    ]
                )
        else:
            expected[mode] = {
                key: counts[key] for key in ("hit", "miss", "cancelled", "disappeared")
            }
            expected[mode].update(hit_latency_ms=hit_latency, aim_age_ms=ages)
        output[mode] = {
            "hits": hits,
            "misses": counts["miss"],
            "moving_trials": len(moving),
            "without_pointer": len(moving) - len(latencies),
            "aim_age_ms": ages,
            "hit_latency_ms": hit_latency,
            "center_error_px": distribution(distances[mode]),
            "withheld_scenarios": sorted(
                row["scenario"] for row in all_rows if row["scenario"] != "moving"
            ),
        }
        if predictive:
            output[mode].update(expected[mode])
    return expected, output


def audit_motion(data, platform, *, predictive):
    modes = (*BASELINE, "predictive") if predictive else BASELINE
    decision = data["decision_ms" if predictive else "decision_delay_ms"]
    sample = data["sample_ms" if predictive else "sample_delay_ms"]
    pace = data["user_pace_ms"] if predictive else 0
    require(
        data["platform"] == platform
        and data["browser"] == ("Edge" if platform == "Windows" else "Chromium")
        and isinstance(data["browser_version"], str)
        and bool(data["browser_version"])
        and integer(decision, 30, 1000)
        and integer(sample, 5, 100)
        and integer(pace, 0, 2000),
        "invalid motion platform, browser or pacing",
    )
    observed = {mode: set() for mode in modes}
    guards = {mode: {} for mode in modes}
    distances = {mode: [] for mode in modes}
    baseline_guards = {"cancel": "cancelled", "disappear": "disappeared"}
    for row in data["rows"]:
        mode, scenario = row["mode"], row["scenario"]
        key = (row["speed_px_s"], row["target"], row["seed"])
        require(
            mode in modes
            and integer(key[0], 1, 1200)
            and key[1] in PALETTE
            and integer(key[2], 1, 30)
            and integer(row["samples"], 0, 1000)
            and integer(row["network_attempts"], 0, 0)
            and row["errors"] == [],
            "invalid motion trial, reported error or network attempt",
        )
        distance = audit_pointer(
            row, max(decision, pace) if mode == "predictive" else decision
        )
        if scenario == "moving":
            require(
                key not in observed[mode] and row["samples"] >= 2,
                "duplicate moving trial or insufficient samples",
            )
            observed[mode].add(key)
            require(
                row["outcome"]
                == ("hit" if distance is not None and distance <= RADIUS else "miss"),
                "motion outcome does not match pointer receipt",
            )
            if distance is not None:
                distances[mode].append(distance)
        else:
            outcomes = PREDICTIVE_GUARDS if mode == "predictive" else baseline_guards
            require(
                scenario in outcomes
                and scenario not in guards[mode]
                and key[2] == 1
                and row["outcome"] == outcomes[scenario]
                and distance is None,
                "missing, duplicate or unsafe motion guard",
            )
            guards[mode][scenario] = key[:2]
        if predictive:
            require(
                number(row["trial_wall_ms"], row["latency_ms"] or 0),
                "inconsistent wall-clock timing",
            )
        if mode == "predictive":
            reason, lead = row["decision"], row["lead_px"]
            require(
                isinstance(reason, str) and bool(reason) and number(lead, 0, 6.5),
                "invalid predictive decision or lead",
            )
            if scenario.startswith("stop-"):
                samples = row["samples"]
                phase_samples = {
                    "stop-initial": samples == 0,
                    "stop-pace": samples == 1,
                    "stop-confirm": samples >= 3,
                    "stop-dispatch": samples >= 3,
                }
                require(
                    reason == "stopped" and lead == 0 and phase_samples[scenario],
                    "predictor did not record the required Stop checkpoint",
                )
            if scenario in {"crossing", "duplicate"}:
                require(
                    reason in {"ambiguous-track", "target-unconfirmed"},
                    "predictive ambiguity was not exercised",
                )
            if distance is None:
                require(
                    row["click_ack_ms"] is None
                    and row["final_capture_to_ack_ms"] is None,
                    "predictive acknowledgement without input",
                )
            else:
                require(
                    number(row["click_ack_ms"])
                    and number(
                        row["final_capture_to_ack_ms"],
                        row["aim_age_ms"] + row["click_ack_ms"],
                        row["trial_wall_ms"],
                    )
                    and (lead > 0) == (reason == "bounded-lead"),
                    "inconsistent predictive event timing or lead",
                )
    if predictive:
        observed_serial = observed["serial"]
        speeds = {speed for speed, _, _ in observed_serial}
        targets = {target for _, target, _ in observed_serial}
        repeats = max((seed for _, _, seed in observed_serial), default=0)
    else:
        speeds, targets, repeats = data["speeds_px_s"], data["targets"], data["repeats"]
        require(
            isinstance(speeds, list)
            and 1 <= len(speeds) <= 8
            and all(integer(v, 1, 1200) for v in speeds)
            and len(speeds) == len(set(speeds))
            and unique_names(targets)
            and set(targets) <= PALETTE
            and integer(repeats, 1, 30),
            "invalid configured motion grid",
        )
    expected_grid = set(product(speeds, targets, range(1, repeats + 1)))
    require(
        expected_grid and all(trials == expected_grid for trials in observed.values()),
        "moving trial grid is not paired and complete",
    )
    for mode in modes:
        expected_guards = PREDICTIVE_GUARDS if mode == "predictive" else baseline_guards
        require(
            guards[mode].keys() == expected_guards.keys(),
            "motion guard coverage is incomplete",
        )
    guarding = {
        position for scenarios in guards.values() for position in scenarios.values()
    }
    require(
        len(guarding) == 1 and guarding <= set(product(speeds, targets)),
        "motion guard trial settings disagree",
    )
    expected, output = summarize_motion(data["rows"], distances, modes, predictive)
    require(
        matching(expected, data["summary"]),
        "motion summary disagrees with trial metrics",
    )
    require(
        data["guards_passed" if predictive else "passed"] is True,
        "motion report declares failed safeguards",
    )
    return {
        "trials": len(data["rows"]),
        "speeds_px_s": sorted(speeds),
        "targets": sorted(targets),
        "repeats": repeats,
        "modes": output,
    }


def audit_capture(data):
    require(
        data["platform"] == "Windows"
        and data["scope"] == "window"
        and data["ended"] is True
        and data["picker_available"] is True
        and data["absent_refused"] is True
        and data["verified"] is True,
        "capture scope or Stop",
    )
    hits = data["hits"]
    require(
        [row["label"] for row in hits]
        == ["Garden path", "Meeting notes", "Winter garden"],
        "hidden query order",
    )
    for row in hits:
        calls = row["ocr_calls"]
        require(
            row["center_check"] is True
            and integer(row["wait_ms"], 1, 25000)
            and isinstance(calls, list)
            and 0 < len(calls) <= 12
            and calls[-1]["count"] == 1
            and all(integer(c["ms"]) and integer(c["count"], 0, 2) for c in calls),
            "unverified capture result",
        )
    return {
        "scope": data["scope"],
        "labels": len(hits),
        "median_wait_ms": median(h["wait_ms"] for h in hits),
    }


FROZEN_PLANNER = "2ab7500267c5d3fec8a4685e9d543e18c6791485afe931162f77537260506189"


def audit_suite(
    root, data, platform, dataset, *, revised=False, blind=False, plans_only=False
):
    if __package__:
        from .audit_language import audit as score
    else:
        from audit_language import audit as score
    raw = (root / "eval" / dataset).read_bytes()
    planner_sha = FROZEN_PLANNER
    if revised:
        planner_sha = hashlib.sha256(
            (root / "language/planner.py").read_bytes()
        ).hexdigest()
        require(
            data["parser_sha256"]
            == {
                name: hashlib.sha256(
                    (root / "language" / name).read_bytes()
                ).hexdigest()
                for name in ("chart_phrases.py", "heading_phrases.py")
            },
            "parser identity",
        )
    require(
        data["platform"] == platform
        and hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        == data["inputs_sha256"]
        and planner_sha == data["planner_sha256"],
        "suite identity",
    )
    cases = parse(raw.decode("utf-8"))
    if plans_only:
        require(
            len(data["cases"]) == len(cases)
            and all(
                row["id"] == case["id"]
                and row["instruction"] == case["instruction"]
                and matching(case["expected"], row["actions"])
                and (row["clarify"] is None if row["actions"] else bool(row["clarify"]))
                and row["results"] == []
                and number(row["planning_ms"])
                for case, row in zip(cases, data["cases"])
            ),
            "revised planner output mismatch",
        )
        return {"exact_plans": len(cases), "execution": False}
    report = score(cases, data)
    summary = report["overall"]
    require(
        report["ok"]
        and (blind or summary["cases"] == summary["exact_plans"])
        and summary["verified_actions"] == summary["checked_actions"]
        and (blind or summary["verified_actions"] == summary["expected_actions"]),
        "plan or application result mismatch",
    )
    return {
        "cases": summary["cases"],
        "exact_plans": summary["exact_plans"],
        "misses": report["incorrect_plans"],
        "verified_actions": summary["verified_actions"],
        "abstentions": summary["correct_abstentions"],
    }


def audit_reader(data, platform):
    require(
        data["platform"] == platform and data["passed"] is True,
        "unverified OCR benchmark",
    )
    cases = data["cases"]
    expected = {
        "heading": 1,
        "small_clutter": 1,
        "absent": 0,
        "selected_crop": 1,
        "duplicate": 2,
        "color_duplicate": 2,
    }
    require(
        len(cases) == len(expected)
        and {c["case"]: c["expected_matches"] for c in cases} == expected,
        "OCR scene coverage",
    )
    for c in cases:
        require(
            c["correct"]["production"] is True
            and c["correct"]["original_rgb"] is True
            and c["exact_baseline_boxes"]["production"] is True,
            "changed boxes",
        )
        for key in ("production", "original_rgb", "gray_trial"):
            samples = c["samples_ms"][key]
            require(
                len(samples) == data["repeats"]
                and len(samples) > 0
                and all(number(t) for t in samples)
                and median(samples) == c["median_ms"][key],
                "OCR timing",
            )
    return {
        "production_ms": {c["case"]: c["median_ms"]["production"] for c in cases},
        "gray_misses": [c["case"] for c in cases if not c["correct"]["gray_trial"]],
    }


def audit_integration(data, platform, topic):
    require(data["platform"] == platform, "incorrect machine")
    if topic == "project":
        flags = (
            "saved_draft_roundtrip",
            "invalidated_prior_plan",
            "reset",
            "single_use",
        )
        require(
            data["files_before_review"] == 0
            and data["files_published"] == 3
            and data["verified_actions"]
            == [
                {"verb": "pin", "target": "coral"},
                {
                    "verb": "heading",
                    "title": "Field review",
                    "text": "Pens & ink are ready.",
                },
                {"verb": "chart", "items": [["Pens", 7], ["Ink", 2]]},
                {"verb": "pdf", "text": "Approved inventory."},
            ]
            and data["chart"]
            == {
                "rows": [["Item", "Value"], ["Pens", 7], ["Ink", 2]],
                "chart": "bar",
                "categories": "Items!$A$2:$A$3",
                "values": "Items!$B$2:$B$3",
            },
            "saved workflow or artifacts",
        )
    elif topic == "observer":
        flags = (
            "unique_match",
            "duplicate_refused",
            "changed_view_discarded",
            "stop_discards_late_reply",
            "whole_display_refused",
            "unchanged_skipped",
            "cropped_pixels_only",
            "outside_region_ignored",
            "preview_coordinates_verified",
            "selection_discards_late_reply",
            "resize_requires_new_scope",
        )
        require(data["source"] == "generated canvas video stream", "unattributed video")
    elif topic == "answer":
        flags = ("cancelled_during_stream", "fresh_plan")
        require(
            integer(data["visible_partial_updates"], 2)
            and data["execution_enabled_from_answer"] is False
            and all(
                term in data["answer"].casefold()
                for term in ("archive atlas", "pin fern")
            ),
            "stream isolation",
        )
    else:
        flags = (
            "preload_only",
            "floating_stop",
            "original_cancelled",
            "replanned_manually",
            "mute_discards_queued_revision",
        )
        require(
            integer(data["dispatches"], 0, 0)
            and data["shortcut_message"] is (platform == "Windows")
            and data["idle_draft"] == "download lemon"
            and data["revision"] == "archive atlas",
            "revision or unauthorized execution",
        )
    require(all(data[f] is True for f in flags), "incomplete " + topic)
    return {"verified_flags": len(flags)}


def audit_workbench(data, browser, headed=False):
    flags = (
        "verified",
        "pace_edit_invalidated",
        "progress_verified",
        "partial_english_refused",
        "stale_workspace_denied",
        "unexpected_key_cancelled_drag",
        "held_button_released",
        "edit_invalidated",
        "replay_denied",
        "stopped_mid_type",
    )
    require(
        all(data[key] is True for key in flags)
        and data["browser"] == browser
        and data["headed"] is headed
        and integer(data["network_attempts"], 0, 0),
        "workbench isolation or input interruption",
    )
    order = ["Done", "Draft", "Review"]
    require(
        data["operations"]
        == [
            "move",
            "click",
            "select_all",
            "type",
            "select_all",
            "copy",
            "click",
            "type",
            "paste",
            "drag",
            "scroll",
        ]
        and data["english_result"] == {"text": "Agenda", "order": order, "scroll": 100}
        and data["result"]["text"] == "Ready for review. Ready for review."
        and data["result"]["order"] == order
        and integer(data["result"]["scroll"], 80),
        "workbench readback",
    )
    return {"browser": browser, "headed": headed, "operations": len(data["operations"])}


def audit_launcher(data, platform):
    panels = data["panels"]
    require(
        set(panels) == {"reviewed", "live", "observer", "workbench"}
        and "Microphone off." in data["setup"]
        and "Local planner model verified." in data["setup"]
        and panels["reviewed"]["title"] == "Glide"
        and "Live lab" in panels["live"]["title"]
        and all(panels[k]["audio_controls"] is True for k in ("reviewed", "live")),
        "launcher startup",
    )
    audit_integration(panels["observer"], platform, "observer")
    return audit_workbench(
        panels["workbench"], "Edge" if platform == "Windows" else "Chromium"
    )


def audit_shortcut(data):
    require(
        data["shortcut"] == "Ctrl+Alt+Shift+F10"
        and data["physical_input_tested"] is False
        and all(
            data[k] is True
            for k in (
                "registered",
                "duplicate_denied",
                "own_queue_callback",
                "released_and_reacquired",
            )
        ),
        "shortcut message test",
    )
    return {"message_received": True, "physical_input_tested": False}


def audit(root, *, allow_pending=False):
    reports, failures, pending = {}, {}, []

    def check(path, handler, *, optional=False, jsonl=False):
        name = path.as_posix()
        try:
            raw = (root / path).read_bytes()
            text = raw.decode("utf-8-sig")
            data = (
                [parse(line) for line in text.splitlines() if line.strip()]
                if jsonl
                else parse(text)
            )
            reports[name] = {"sha256": hashlib.sha256(raw).hexdigest(), **handler(data)}
        except FileNotFoundError:
            if optional and allow_pending:
                pending.append(name)
            else:
                failures[name] = "evidence file is missing"
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
            failures[name] = str(error)

    for platform in ("Windows", "Linux"):
        suffix = platform.casefold()
        check(
            ALPHA / f"warm-{suffix}.json",
            lambda data, platform=platform: audit_warm(data, platform),
        )
        check(
            ALPHA / f"panel-{suffix}.json",
            lambda data, platform=platform: audit_panel(data, platform),
        )
        check(ALPHA / f"audio-{suffix}.jsonl", audit_audio, jsonl=True)
        for suite, dataset in (
            ("regression", "regression.json"),
            ("qualification", "qualification.json"),
            ("preview", "preview_requests.json"),
        ):
            check(
                ALPHA / f"{suite}-{suffix}.json",
                lambda data, p=platform, k=dataset: audit_suite(root, data, p, k),
            )
        for topic in ("project", "observer", "answer", "controls"):
            check(
                ALPHA / f"{topic}-{suffix}.json",
                lambda data, p=platform, t=topic: audit_integration(data, p, t),
            )
        check(
            ALPHA / f"ocr-{suffix}.json", lambda data, p=platform: audit_reader(data, p)
        )
        check(
            ALPHA / f"launcher-{suffix}.json",
            lambda data, p=platform: audit_launcher(data, p),
        )
        check(
            ALPHA / f"desk-before-{suffix}.json",
            lambda data, p=platform: audit_suite(
                root, data, p, "desk.json", blind=True
            ),
        )
        check(
            ALPHA / f"desk-after-{suffix}.json",
            lambda data, p=platform: audit_suite(
                root, data, p, "desk.json", revised=True
            ),
        )
        for dataset in ("qualification", "preview_requests"):
            check(
                ALPHA / f"replan-{dataset}-{suffix}.json",
                lambda data, p=platform, k=dataset: audit_suite(
                    root, data, p, k + ".json", revised=True, plans_only=True
                ),
            )
    check(
        ALPHA / "workbench-headed-linux.json",
        lambda data: audit_workbench(data, "Chromium", True),
    )
    check(ALPHA / "stop-key-windows.json", audit_shortcut)
    check(ALPHA / "attended-strict-windows.json", audit_capture)
    check(ALPHA / "heading-windows.json", audit_heading)
    check(
        ALPHA / "motion-windows.json",
        lambda data: audit_motion(data, "Windows", predictive=False),
    )
    check(
        MOTION / "evidence-linux.json",
        lambda data: audit_motion(data, "Linux", predictive=False),
    )
    linux_predictive = {
        "evidence-predictive-linux.json",
        "evidence-extra-speeds-linux.json",
        "evidence-pace300-linux.json",
    }
    linux_predictive.update(
        p.name for p in (root / MOTION).glob("*predict*linux*.json")
    )
    for name in sorted(linux_predictive):
        check(MOTION / name, lambda data: audit_motion(data, "Linux", predictive=True))
    check(
        ALPHA / "motion-predictive-windows.json",
        lambda data: audit_motion(data, "Windows", predictive=True),
        optional=True,
    )
    return {
        "ok": not failures,
        "complete": not (failures or pending),
        "reports": reports,
        "failures": failures,
        "pending": pending,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="runtime root containing the evidence"
    )
    parser.add_argument(
        "--allow-pending-windows",
        action="store_true",
        help="report missing predictive Windows evidence as pending",
    )
    args = parser.parse_args()
    result = audit(args.root, allow_pending=args.allow_pending_windows)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
