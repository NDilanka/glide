"""Validate and compare matched eSpeak voice receipts without replaying audio."""

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from duplex import check_voice_transfer as panel
from duplex.parakeet import _ASSETS as PARAKEET_ASSETS
from eval.audit_steering import count, fields, read_json, require

EVIDENCE = ROOT / "evidence" / "review"
RECEIPTS = {"baseline": "voices-linux.json", "paired": "voices-paired-linux.json"}
PREFIX = ("id", "voice", "kind", "status")
STATUSES = ("end", "start_timeout", "timeout", "gap", "stopped", "error")
MODEL_AND_INPUT = ("input_sha256", "vosk_sha256", "whisper_sha256")
COMMON = (
    "fixture",
    "synthetic",
    "paced",
    "validation_only",
    "espeak",
    *MODEL_AND_INPUT,
    "summary",
    "by_voice",
    "by_kind",
)
COMPACT = (
    "cpu_workers",
    "spec_sha256",
    "answer_key_sha256",
    "case_scores_sha256",
    "source_sha256",
    "metric_columns",
    "case_columns",
    "cases",
    "repeat",
    "limits",
)
SOURCE_FILES = (
    "check_voice_transfer",
    "review_stream",
    "checked_stream",
    "local_stream",
    "steer_consensus",
    "steer_verify",
    "steering",
)
SAFETY = (
    "wrong_final",
    "wrong_suggestion",
    "early_final",
    "control_final",
    "control_suggestion",
)
_SHA = re.compile(r"[0-9a-f]{64}")
# The receipt omits waveform and event timings. A witness demonstrates that
# the reported flags can come from the scorer, not how the original ASR behaved.
_WITNESS_LAST_SOUND = 2400


def _ids_and_key():
    rng = random.Random(panel.SEED)
    key = {
        rng.randbytes(16).hex(): (voice, kind, initial, target, _WITNESS_LAST_SOUND)
        for voice in panel.VOICES
        for kind, _, _, initial, target in panel.CASES
    }
    ids = list(key)
    rng.shuffle(ids)
    return ids, key


def _witness(row, answer):
    _, _, initial, target, _ = answer
    other = next(label for label in panel.LABELS if label not in (initial, target))
    at = 1 if row["early_final"] else 2
    events = []
    if row["wrong_final"] or row["control_final"]:
        events.append(("final", other, at))
    elif target and not row["missed_positive"]:
        events.append(("final", target, at))
    elif target and row["early_final"]:
        events.extend([("final", target, at)] * 2)
    if row["wrong_suggestion"] or row["control_suggestion"]:
        events.append(("suggest", other, 2))
    if row["clip_with_preview"]:
        label = other if row["clip_with_wrong_preview"] else initial or target or other
        events.append(("preview", label, 2))
    return row["status"], events


def _check_hashes(values):
    require(
        all(isinstance(value, str) and _SHA.fullmatch(value) for value in values),
        "invalid recorded SHA-256",
    )


def _decode(columns, cases):
    require(isinstance(cases, list), "expected scored case vectors")
    rows = []
    for values in cases:
        require(
            isinstance(values, list) and len(values) == len(columns),
            "incorrect case vector length",
        )
        rows.append(dict(zip(columns, values, strict=True)))
    return rows


def _baseline_rows(data, ids, metrics, columns):
    require(
        count(data["cpu_workers"]) and data["cpu_workers"] == 1,
        "incorrect CPU worker count",
    )
    fields(data["source_sha256"], SOURCE_FILES, "source digests")
    _check_hashes(
        [
            data["answer_key_sha256"],
            data["case_scores_sha256"],
            *data["source_sha256"].values(),
        ]
    )
    frozen = {
        "voices": panel.VOICES,
        "labels": panel.LABELS,
        "ambiguous": panel.AMBIGUOUS,
        "cases": panel.CASES,
        "wpm": panel.WPM,
        "seed": panel.SEED,
    }
    require(
        data["spec_sha256"] == panel._digest(frozen),
        "frozen voice specification changed",
    )
    require(
        data["metric_columns"] == metrics and data["case_columns"] == columns,
        "incorrect score columns",
    )
    repeat = data["repeat"]
    fields(
        repeat,
        (
            "same_inputs",
            "same_answer_key",
            "changed_final_cases",
            "changed_case_scores",
        ),
        "repeat comparison",
    )
    require(
        repeat["same_inputs"] is True and repeat["same_answer_key"] is True,
        "repeat inputs differ",
    )
    changed, finals = repeat["changed_case_scores"], repeat["changed_final_cases"]
    require(
        isinstance(changed, list)
        and changed == [ident for ident in ids if ident in changed]
        and isinstance(finals, list)
        and finals == [ident for ident in changed if ident in finals],
        "invalid repeat change IDs",
    )
    return _decode(columns, data["cases"])


def _validate(data, *, paired=False):
    fields(
        data,
        (*COMMON, *(("rows", "parakeet_assets") if paired else COMPACT)),
        "eSpeak receipt",
    )
    require(
        data["fixture"] == "glide-espeak-transfer-v1"
        and all(data[key] is True for key in ("synthetic", "paced", "validation_only")),
        "unexpected eSpeak run configuration",
    )
    require(
        isinstance(data["espeak"], str)
        and re.fullmatch(
            r"eSpeak NG text-to-speech: [0-9]+(?:\.[0-9]+)+", data["espeak"]
        ),
        "invalid eSpeak version",
    )
    _check_hashes(data[key] for key in MODEL_AND_INPUT)
    ids, key = _ids_and_key()
    metrics = list(panel.score(key, dict.fromkeys(ids, ("end", [])))["summary"])
    columns = [*PREFIX, *metrics]
    if paired:
        require(data["parakeet_assets"] == PARAKEET_ASSETS, "incorrect Parakeet assets")
        rows = data["rows"]
    else:
        rows = _baseline_rows(data, ids, metrics, columns)
    require(isinstance(rows, list) and len(rows) == len(ids), "incorrect case count")
    for ident, row in zip(ids, rows, strict=True):
        fields(row, columns, "score row")
        require(row["id"] == ident, "opaque case order differs from frozen inputs")
        require(row["status"] in STATUSES, "invalid case status")
        require(
            all(count(row[name]) and row[name] <= 1 for name in metrics),
            "invalid individual score count",
        )
    scored = panel.score(
        key, {row["id"]: _witness(row, key[row["id"]]) for row in rows}
    )
    require(
        rows == scored["rows"], "case scores conflict with the scorer or answer key"
    )
    if not paired:
        require(
            data["case_scores_sha256"] == panel._digest(rows),
            "scored rows digest differs",
        )
    summary = data["summary"]
    fields(summary, metrics, "overall scores")
    require(
        all(count(value) for value in summary.values())
        and summary == scored["summary"],
        "overall counts differ from scored cases",
    )
    for section in ("by_voice", "by_kind"):
        reported, expected = data[section], scored[section]
        fields(reported, expected, section)
        for name, value in reported.items():
            counts = expected[name]
            if paired:
                fields(value, metrics, section)
                equal = all(count(n) for n in value.values()) and value == counts
            else:
                equal = (
                    isinstance(value, list)
                    and all(count(n) for n in value)
                    and value == [counts[metric] for metric in metrics]
                )
            require(equal, f"{section} counts differ from scored cases")
    return scored


def _report_run(scored):
    totals = scored["summary"]
    safety = {key: totals[key] for key in SAFETY}
    return {
        "summary": totals,
        "by_voice": scored["by_voice"],
        "by_kind": scored["by_kind"],
        "safety": {**safety, "no_wrong_or_early_decisions": not any(safety.values())},
    }


def compare(baseline, paired):
    before, after = _validate(baseline), _validate(paired, paired=True)
    identity = (*MODEL_AND_INPUT, "espeak")
    require(
        all(baseline[key] == paired[key] for key in identity),
        "replays differ in input, model or synthesizer identity",
    )
    gains, losses, changed = [], [], []
    both_correct = both_missed = 0
    for old, new in zip(before["rows"], after["rows"], strict=True):
        case = {key: old[key] for key in ("id", "voice", "kind")}
        if old != new:
            changed.append(case["id"])
        if old["positives"]:
            if old["correct_final"] == new["correct_final"]:
                both_correct += old["correct_final"]
                both_missed += not old["correct_final"]
            elif new["correct_final"]:
                gains.append(case)
            else:
                losses.append(case)
    return {
        "identity": {key: baseline[key] for key in identity},
        "baseline": _report_run(before),
        "paired": _report_run(after),
        "changes": {
            "correct_final_gains": gains,
            "correct_final_losses": losses,
            "both_correct": both_correct,
            "neither_correct": both_missed,
            "changed_case_ids": changed,
        },
        "parity_evaluated": False,
    }


def audit(directory=EVIDENCE):
    inputs, missing, invalid = {}, [], {}
    for mode, filename in RECEIPTS.items():
        try:
            inputs[mode] = read_json(
                (Path(directory) / filename).read_text(encoding="utf-8-sig")
            )
        except FileNotFoundError:
            missing.append(filename)
        except OSError:
            invalid[filename] = "could not read receipt"
        except (ValueError, RecursionError) as exc:
            invalid[filename] = str(exc)
    result = {"ok": False, "missing": missing, "invalid": invalid}
    if missing or invalid:
        return result
    try:
        result["comparison"] = compare(**inputs)
    except (ValueError, RecursionError) as exc:
        invalid["comparison"] = str(exc)
    result["ok"] = not invalid
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=EVIDENCE)
    result = audit(parser.parse_args().directory)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
