"""Audit paired local voice review evidence without running speech or browser code."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import count, fields, read_json, require
from eval.audit_turns import journal_check, paced, vale
from eval.audit_voice_action import GROUPS, HOSTS, TRANSFER_GROUPS, attended, holdout
from eval.transcription_pairs import score_pairs

EVIDENCE = ROOT / "evidence" / "review"
SUITES = ("studio", "transfer", "challenge", "unseen", "holdout", "fresh")
TRANSFER_SUITES = ("studio", "transfer", "fresh")
MANUAL_FLAGS = (
    "synthetic",
    "mic_off_at_finish",
    "silent_refused",
    "escape_cancelled",
    "late_cancellation",
    "stop_after_finish",
    "keyboard_finish",
    "full_queue_keeps_end_marker",
    "cancelled_finish_gestures_keep_mic_off",
    "corrected_target",
)
MANUAL_VALE_FLAGS = (
    "synthetic",
    "hands_free_reviewed",
    "no_review_during_manual_pause",
    "mic_off_at_done",
    "keyboard_done",
    "late_cancellation",
    "corrected_target",
    "only_coral_pinned",
    "files_untouched",
)
REPLAY_TOTALS = (
    "missed_targets",
    "control_previews",
    "control_not_abstained",
    "wrong_suggestions",
)


def manual(data, *, simulator=False):
    flags = MANUAL_VALE_FLAGS if simulator else MANUAL_FLAGS
    counts = {"pause_ms": 2500, "clicks_before_approval": 0}
    if simulator:
        counts.update(approved_clicks=1, downloads=0)
    else:
        counts["clicks_after_approval"] = 1
    fields(
        data,
        (*flags, *counts, "browser_version", "finish_to_review_ms"),
        "manual review",
    )
    require(all(data[key] is True for key in flags), "manual review assertion failed")
    require(
        all(count(data[key]) and data[key] == value for key, value in counts.items()),
        "incorrect manual pause or action count",
    )
    require(count(data["finish_to_review_ms"]), "invalid manual review timing")
    require(
        isinstance(data["browser_version"], str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){3}", data["browser_version"]),
        "invalid browser version",
    )
    return data


def attended_repair(data):
    attended(data, 4, direct=False)
    require(
        data["verified"]
        and not any(
            data[key]
            for key in (
                "expired",
                "permission_denied",
                "capture_failed",
                "request_expired",
                "suggest",
            )
        ),
        "expected one verified attended repair",
    )
    return {"trials": 1, "successful_repairs": 1, "receipt": data}


def _load(path, validate, result):
    name = f"{path.parent.name}/{path.name}"
    try:
        return validate(read_json(path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        result["missing"].append(name)
    except OSError:
        result["invalid"][name] = "could not read receipt"
    except (ValueError, TypeError, RecursionError) as exc:
        result["invalid"][name] = str(exc)
    return None


def _miss_reason(row):
    if row["wrong_label"]:
        return "wrong_final"
    if row["wrong_suggestion"]:
        return "wrong_suggestion"
    if not row["complete"]:
        return "multiple_turns" if row["multiple_turns"] else "incomplete_turn"
    if row["correct_suggestion"]:
        return "correct_suggestion_only"
    if row["abstained"]:
        return "abstained"
    return "unconfirmed_final" if row["accepted"] else "unconfirmed_suggestion"


def _details(data):
    misses = {}
    for row in data["trials"]:
        if row["positive"] and not row["correct_final"]:
            cases = misses.setdefault(_miss_reason(row), {"exact": [], "inexact": []})
            cases["exact" if row["exact_words"] else "inexact"].append(row["case"])
    summary = data["summary"]
    return {
        "missed_targets": summary["positive"]["clips"]
        - summary["positive"]["correct_final"],
        "control_previews": summary["control"]["previewed"],
        "control_not_abstained": summary["control"]["clips"]
        - summary["control"]["abstained"],
        "wrong_suggestions": summary["all"]["wrong_suggestion"],
        "miss_cases": misses,
    }


def _replay(directory, host, result):
    paths = []
    matched = []
    for suite in SUITES:
        before_path = (
            directory / f"fresh-old-{host}.json"
            if suite == "fresh"
            else directory.with_name("phrases") / f"{suite}-new-{host}.json"
        )
        after_path = directory / f"{suite}-new-{host}.json"
        groups = TRANSFER_GROUPS if suite in TRANSFER_SUITES else GROUPS

        def validate(data, *, groups=groups):
            holdout(data, groups=groups)
            return data

        before = _load(before_path, validate, result)
        after = _load(after_path, validate, result)
        if before is not None and after is not None:
            paths.append((before_path, after_path))
            matched.append((suite, before, after))

    if len(matched) < 2:
        return None
    try:
        scores = score_pairs(paths)
    except ValueError as exc:
        result["invalid"][f"replay-{host}"] = str(exc)
        return None

    for (suite, before, after), score in zip(matched, scores["pairs"], strict=True):
        old_rows, new_rows = before["trials"], after["trials"]
        score.update(
            suite=suite,
            final_gains=sum(
                not old["correct_final"] and new["correct_final"]
                for old, new in zip(old_rows, new_rows, strict=True)
            ),
            final_losses=sum(
                old["correct_final"] and not new["correct_final"]
                for old, new in zip(old_rows, new_rows, strict=True)
            ),
        )
        score["before"].update(_details(before))
        score["after"].update(_details(after))

    overall = scores["overall"]
    for key in ("final_gains", "final_losses"):
        overall[key] = sum(pair[key] for pair in scores["pairs"])
    for side in ("before", "after"):
        overall[side].update(
            {
                key: sum(pair[side][key] for pair in scores["pairs"])
                for key in REPLAY_TOTALS
            }
        )
        if overall[side]["wrong_finals"] or overall[side]["wrong_suggestions"]:
            result["failures"].append(
                f"replay-{host}-{side} reported a wrong final or suggestion"
            )
    return scores


def audit(directory=EVIDENCE):
    directory = Path(directory).resolve()
    result = {"replay": {}, "checks": {}, "missing": [], "invalid": {}, "failures": []}
    checks = {"attended-repair-windows.json": attended_repair}
    for host in HOSTS:
        replay = _replay(directory, host, result)
        if replay is not None:
            result["replay"][host] = replay
        checks.update(
            {
                f"manual-{host}.json": manual,
                f"manual-vale-{host}.json": lambda data: manual(data, simulator=True),
                f"paced-{host}.json": lambda data: paced(data, prior=False),
                f"journal-{host}.json": journal_check,
                f"vale-{host}.json": vale,
            }
        )
    for filename, check in checks.items():
        verified = _load(directory / filename, check, result)
        if verified is None:
            continue
        result["checks"][filename] = verified
        if filename.startswith("paced-") and verified["summary"]["all"]["wrong_final"]:
            result["failures"].append(f"{filename} reported a wrong final")
    result["ok"] = not (result["missing"] or result["invalid"] or result["failures"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=EVIDENCE)
    result = audit(parser.parse_args().directory)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
