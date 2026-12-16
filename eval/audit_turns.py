"""Validate paired steering replay receipts and summarize paced turn outcomes."""

import argparse
import json
import re
import sys
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import count, fields, read_json, require
from eval.audit_voice_action import HOSTS, VERSIONS, attended, journal, vale
from eval.audit_voice_action import audit as audit_holdout

EVIDENCE = ROOT / "evidence" / "turns"
SUITES = ("holdout", "unseen", "challenge")
MODEL_HASHES = ("vosk_sha256", "whisper_sha256")
INPUT_FIELDS = ("case", "group", "pause_ms", "input_sha256", "last_sound_ms")
PACE_TIMINGS = ("decision_ms", "max_late_ms")
FLAGS = ("wrong_preview", "previewed", "accepted", "correct", "wrong_final", "gap")

# Group and pause metadata from duplex.check_turns, without loading speech code.
CASES = (
    ("direct", 0),
    ("direct", 0),
    ("direct", 0),
    ("repair", 250),
    ("repair", 650),
    ("repair", 950),
    ("repair", 900),
    ("repair", 850),
    ("control", 950),
    ("control", 900),
    ("control", 850),
    ("control", 0),
)


def _sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


def _check_trial(row, index, group, pause_ms):
    fields(
        row, (*INPUT_FIELDS, *PACE_TIMINGS, *FLAGS, "first_preview_ms"), "paced trial"
    )
    require(
        count(row["case"])
        and row["case"] == index
        and row["group"] == group
        and count(row["pause_ms"])
        and row["pause_ms"] == pause_ms,
        f"unexpected paced prompt metadata in case {index}",
    )
    require(_sha256(row["input_sha256"]), f"invalid PCM SHA-256 in case {index}")
    require(
        all(count(row[key]) for key in (*PACE_TIMINGS, "last_sound_ms"))
        and row["last_sound_ms"] > 0
        and row["max_late_ms"] <= row["decision_ms"],
        f"invalid timing in case {index}",
    )
    require(
        all(type(row[key]) is bool for key in FLAGS),
        f"nonboolean flag in case {index}",
    )
    preview = row["first_preview_ms"]
    require(
        row["previewed"] == (preview is not None)
        and (preview is None or count(preview) and preview <= row["decision_ms"])
        and (not row["wrong_preview"] or row["previewed"]),
        f"inconsistent preview in case {index}",
    )
    if group == "control":
        require(
            row["wrong_preview"] == row["previewed"]
            and row["wrong_final"] == row["accepted"],
            f"unscored target on control case {index}",
        )
        expected_correct = not row["accepted"]
    else:
        expected_correct = row["accepted"] and not row["wrong_final"]
    require(
        (not row["wrong_final"] or row["accepted"])
        and row["correct"] == (expected_correct and not row["gap"]),
        f"inconsistent final score in case {index}",
    )


def _summary(rows):
    early = [row for row in rows if row["decision_ms"] < row["last_sound_ms"]]
    return {
        "trials": len(rows),
        **{key: sum(row[key] for row in rows) for key in FLAGS},
        "missed_targets": sum(
            row["group"] != "control" and not row["correct"] for row in rows
        ),
        "preview_before_last_sound": sum(
            row["previewed"] and row["first_preview_ms"] < row["last_sound_ms"]
            for row in rows
        ),
        "premature_decisions": sum(not row["gap"] for row in early),
        "premature_finals": sum(row["accepted"] for row in early),
    }


def paced(data, *, prior):
    fields(
        data,
        ("synthetic", "paced", "prior", *MODEL_HASHES, "direct_median_ms", "trials"),
        "paced receipt",
    )
    require(
        data["synthetic"] is True and data["paced"] is True and data["prior"] is prior,
        "unexpected paced replay configuration",
    )
    require(all(_sha256(data[key]) for key in MODEL_HASHES), "invalid model SHA-256")
    rows = data["trials"]
    require(isinstance(rows, list) and len(rows) == len(CASES), "missing paced trials")
    for index, (row, (group, pause_ms)) in enumerate(zip(rows, CASES, strict=True), 1):
        _check_trial(row, index, group, pause_ms)

    direct = [
        row["decision_ms"] - row["last_sound_ms"]
        for row in rows
        if row["group"] == "direct" and row["correct"]
    ]
    reported = data["direct_median_ms"]
    measured = median(direct) if direct else None
    require(
        (reported is None or type(reported) in (int, float)) and reported == measured,
        "direct median differs from trial timings",
    )
    return {
        "hashes": {key: data[key] for key in MODEL_HASHES},
        "direct_median_ms": measured,
        "summary": {
            "all": _summary(rows),
            **{
                group: _summary([row for row in rows if row["group"] == group])
                for group in ("direct", "repair", "control")
            },
        },
    }


def audit_paced(directory):
    result = {"validated": {}, "missing": [], "invalid": {}, "paired_hosts": []}
    for host in HOSTS:
        receipts = {}
        for version in VERSIONS:
            name = f"paced-{version}-{host}.json"
            try:
                data = read_json((directory / name).read_text(encoding="utf-8-sig"))
                result["validated"][name] = paced(data, prior=version == "old")
                receipts[version] = data
            except FileNotFoundError:
                result["missing"].append(name)
            except OSError:
                result["invalid"][name] = "could not read evidence file"
            except (ValueError, RecursionError) as exc:
                result["invalid"][name] = str(exc)
        if receipts.keys() != set(VERSIONS):
            continue

        old, new = (receipts[version] for version in VERSIONS)
        if any(old[key] != new[key] for key in MODEL_HASHES):
            result["invalid"][host] = "within-host model hash mismatch"
        elif any(
            left[key] != right[key]
            for left, right in zip(old["trials"], new["trials"], strict=True)
            for key in INPUT_FIELDS
        ):
            result["invalid"][host] = "within-host paced input mismatch"
        else:
            result["paired_hosts"].append(host)
    result["ok"] = not result["missing"] and not result["invalid"]
    return result


def all_results(directory=EVIDENCE):
    result = {suite: audit_holdout(directory, suite) for suite in SUITES}
    result["paced"] = audit_paced(directory)
    result["ok"] = all(section["ok"] for section in result.values())
    return result


def offsets(data):
    fields(data, ("synthetic", "inference", "rows"), "packet alignment report")
    require(
        data["synthetic"] is True and data["inference"] is False,
        "expected a synthetic endpoint sweep",
    )
    rows = data["rows"]
    cases = [i for i, (_, pause) in enumerate(CASES, 1) if pause]
    require(isinstance(rows, list) and len(rows) == len(cases), "incomplete sweep")
    for row, index in zip(rows, cases, strict=True):
        fields(row, ("case", "offsets", "early", "missing"), "sweep row")
        require(
            all(count(v) for v in row.values())
            and row["case"] == index
            and row["offsets"] == 1200
            and row["early"] + row["missing"] <= 1200,
            "invalid alignment totals",
        )
    return {k: sum(r[k] for r in rows) for k in ("offsets", "early", "missing")}


def journal_check(data):
    rest = dict(data)
    for key in ("paused_correction", "paused_veto"):
        require(rest.pop(key, None) is True, "missing pause check")
    journal(rest)
    return data


def complete_report(directory=EVIDENCE):
    result = all_results(directory)
    result["errors"] = {}
    filename = "attended-repair-windows.json"
    try:
        result[filename] = attended(
            read_json((directory / filename).read_text(encoding="utf-8-sig")),
            4,
            direct=False,
        )
    except (OSError, ValueError, RecursionError):
        result["ok"] = False
        result["errors"][filename] = "missing or invalid correction report"
    for host in HOSTS:
        for name, check in (
            ("journal", journal_check),
            ("vale", vale),
            ("offsets", offsets),
        ):
            filename = f"{name}-{host}.json"
            try:
                result[filename] = check(
                    read_json((directory / filename).read_text(encoding="utf-8-sig"))
                )
            except (OSError, ValueError, RecursionError, TypeError):
                result["ok"] = False
                result["errors"][filename] = "missing or invalid receipt"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE)
    result = complete_report(parser.parse_args().evidence_dir)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
