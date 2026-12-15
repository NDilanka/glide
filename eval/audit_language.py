"""Audit recorded action plans and application readback against a held-out set."""

import argparse
import json
import math
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from statistics import median

ARCHIVE_FOLDERS = {
    "atlas": "reports",
    "cedar": "reports",
    "delta": "reports",
    "april": "invoices",
}
TARGETS = {
    "archive": ARCHIVE_FOLDERS,
    "pin": ("coral", "fern", "quartz"),
    "download": ("lemon", "mocha", "basil"),
}


def valid_items(items):
    return isinstance(items, list) and all(
        isinstance(row, list)
        and len(row) == 2
        and isinstance(row[0], str)
        and type(row[1]) is int
        for row in items
    )


def valid_action(action):
    if not isinstance(action, dict) or not isinstance(action.get("verb"), str):
        return False
    verb = action["verb"]
    if verb in TARGETS:
        target = action.get("target")
        return (
            set(action) == {"verb", "target"}
            and isinstance(target, str)
            and target in TARGETS[verb]
        )
    if verb == "heading":
        return set(action) == {"verb", "title", "text"} and all(
            isinstance(action[key], str) and action[key].strip()
            for key in ("title", "text")
        )
    if verb in ("write", "pdf"):
        return set(action) == {"verb", "text"} and isinstance(action["text"], str)
    return (
        verb in ("sheet", "chart")
        and set(action) == {"verb", "items"}
        and valid_items(action["items"])
        and (verb != "chart" or 1 <= len(action["items"]) <= 12)
    )


def valid_actions(actions):
    return isinstance(actions, list) and all(map(valid_action, actions))


def office_matches(action, result):
    if result.get("verified") is not True:
        return False
    if action["verb"] == "heading":
        data = result.get("readback")
        return (
            result.get("app") == "writer"
            and data == {"title": action["title"], "text": action["text"], "level": 1}
            and type(data["level"]) is int
        )
    if action["verb"] == "write":
        return result.get("app") == "writer" and result.get("readback") == {
            "text": action["text"]
        }
    if action["verb"] == "pdf":
        return result.get("app") == "calc" and result.get("readback") == {
            "text": " ".join(action["text"].split())
        }
    items = action["items"]
    total = sum(value for _, value in items)
    formula = f"SUM(B2:B{len(items) + 1})" if items else "SUM(B1:B1)"
    readback = result.get("readback")
    if result.get("app") != "calc" or not isinstance(readback, dict):
        return False
    rows = readback.get("rows")
    if action["verb"] == "chart":
        last = len(items) + 1
        return (
            isinstance(rows, list)
            and valid_items(rows[1:])
            and readback == {
                "chart": "bar",
                "rows": [["Item", "Value"], *items],
                "categories": f"Items!$A$2:$A${last}",
                "values": f"Items!$B$2:$B${last}",
            }
        )
    return (
        isinstance(rows, list)
        and rows == [["Item", "Value"], *items, ["Total", total]]
        and valid_items(rows[1:])
        and type(readback.get("total")) is int
        and readback["total"] == total
        and readback.get("formula") == formula
    )


def sim_matches(action, result):
    verb, target = action["verb"], action["target"]
    before, after = result.get("before"), result.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    keys = ("files", "notes", "downloads")
    if any(
        not isinstance(state.get(key), list)
        or any(not isinstance(entry, dict) for entry in state[key])
        for state in (before, after)
        for key in keys
    ):
        return False
    expected = deepcopy({key: before[key] for key in keys})
    downloads = []
    if verb == "download":
        downloaded = {
            "filename": f"{target}.txt",
            "content": f"{target.title()} report\n",
        }
        if any(
            entry.get("filename") == downloaded["filename"]
            for entry in expected["downloads"]
        ):
            return False
        downloads.append(downloaded)
        expected["downloads"].append(downloaded)
    else:
        collection, field = (
            ("files", "folder") if verb == "archive" else ("notes", "pinned")
        )
        original = ARCHIVE_FOLDERS[target] if verb == "archive" else False
        entries = [entry for entry in expected[collection] if entry.get("id") == target]
        if len(entries) != 1 or entries[0].get(field) != original:
            return False
        if verb == "pin" and entries[0][field] is not False:
            return False
        entries[0][field] = "archive" if verb == "archive" else True
        if verb == "pin" and any(
            type(entry.get("pinned")) is not bool for entry in after["notes"]
        ):
            return False
    return result.get("downloads") == downloads and all(
        after[key] == expected[key] for key in keys
    )


def effect_matches(action, result):
    if not isinstance(result, dict) or result.get("errors") != []:
        return False
    if action["verb"] in TARGETS:
        return sim_matches(action, result)
    return office_matches(action, result)


def valid_case_result(case, expected):
    if not isinstance(case, dict):
        return False
    duration = case.get("planning_ms")
    return (
        case.get("id") == expected["id"]
        and case.get("instruction") == expected["instruction"]
        and valid_actions(case.get("actions"))
        and "clarify" in case
        and (case["clarify"] is None or isinstance(case["clarify"], str))
        and type(duration) in (int, float)
        and 0 <= duration < math.inf
        and isinstance(case.get("results"), list)
    )


def audit(heldout, report):
    if (
        not isinstance(heldout, list)
        or not heldout
        or any(
            not isinstance(case, dict)
            or any(
                not isinstance(case.get(key), str) or not case[key]
                for key in ("id", "instruction", "category")
            )
            or not valid_actions(case.get("expected"))
            for case in heldout
        )
        or len({case["id"] for case in heldout}) != len(heldout)
    ):
        return {"ok": False, "invalid_structure": ["invalid holdout"]}
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("platform"), str)
        or not report["platform"].strip()
        or not isinstance(report.get("cases"), list)
    ):
        return {"ok": False, "invalid_structure": ["invalid report envelope"]}

    def counts():
        return dict.fromkeys(
            (
                "cases",
                "reported_cases",
                "exact_plans",
                "actionable_cases",
                "matched_actionable_cases",
                "abstention_cases",
                "correct_abstentions",
                "expected_actions",
                "checked_actions",
                "verified_actions",
                "verified_actionable_cases",
            ),
            0,
        )

    overall = counts()
    categories = defaultdict(counts)
    invalid_structure = []
    if len(report["cases"]) != len(heldout):
        invalid_structure.append("report case count does not match holdout")
    incorrect_plans = []
    unexpected_actions = []
    execution_failures = []
    durations = []
    for index, case in enumerate(heldout):
        key, expected = case["id"], case["expected"]
        category = categories[case["category"]]

        def count(name, amount=1, category=category):
            overall[name] += amount
            category[name] += amount

        count("cases")
        count("actionable_cases" if expected else "abstention_cases")
        count("expected_actions", len(expected))
        if index >= len(report["cases"]):
            continue
        received = report["cases"][index]
        if not valid_case_result(received, case):
            invalid_structure.append(f"{key}: invalid case or position")
            continue
        count("reported_cases")
        durations.append(received["planning_ms"])
        actions, results = received["actions"], received["results"]
        if actions != expected:
            incorrect_plans.append(key)
            if not expected:
                unexpected_actions.append(key)
            if results:
                execution_failures.append(
                    {"id": key, "reason": "results for incorrect plan"}
                )
            continue
        count("exact_plans")
        if expected:
            count("matched_actionable_cases")
        else:
            count("correct_abstentions")
        if len(expected) != len(results):
            execution_failures.append(
                {"id": key, "reason": "result count differs from matched plan"}
            )
        verified = 0
        for offset, (action, result) in enumerate(zip(expected, results)):
            count("checked_actions")
            if effect_matches(action, result):
                count("verified_actions")
                verified += 1
            else:
                execution_failures.append(
                    {"id": key, "action_index": offset, "reason": "effect not verified"}
                )
        if expected and verified == len(expected) == len(results):
            count("verified_actionable_cases")

    def rates(group):
        for name, numerator, denominator in (
            ("exact_plan_rate", "exact_plans", "cases"),
            ("correct_abstention_rate", "correct_abstentions", "abstention_cases"),
            (
                "actionable_effect_coverage",
                "verified_actionable_cases",
                "actionable_cases",
            ),
        ):
            group[name] = (
                group[numerator] / group[denominator] if group[denominator] else None
            )
        return group

    return {
        "ok": not (invalid_structure or unexpected_actions or execution_failures),
        "platform": report["platform"],
        "overall": rates(overall),
        "categories": {
            category: rates(group) for category, group in sorted(categories.items())
        },
        "median_planning_ms": median(durations) if durations else None,
        "incorrect_plans": incorrect_plans,
        "unexpected_actions": unexpected_actions,
        "execution_failures": execution_failures,
        "invalid_structure": invalid_structure,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument(
        "--heldout", type=Path, default=Path(__file__).with_name("heldout.json")
    )
    args = parser.parse_args()
    try:
        summary = audit(
            json.loads(args.heldout.read_text(encoding="utf-8")),
            json.loads(args.report.read_text(encoding="utf-8")),
        )
    except (OSError, ValueError) as error:
        summary = {"ok": False, "invalid_structure": [str(error)]}
    print(json.dumps(summary, indent=2, allow_nan=False))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
