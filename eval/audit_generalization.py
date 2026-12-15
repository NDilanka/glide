"""Check saved synthetic follow-up, room, GGUF and worker-cost evidence."""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_development import matching, number, parse, require
from voice.check_generalization import (
    FRAME_MS,
    PREROLL_MS,
    RATE,
    corpus,
    score,
    summarize,
)

EVIDENCE = Path("evidence/generalization")
BASELINE_SOURCE = "a19d9c7:voice/followup.py"
BASELINE_SHA256 = "9735b795eb9d7e4543582443c423ebd72acf118ff1acfff97f909535004aed83"
PAIR_FIELDS = (
    "platform",
    "model",
    "model_sha256",
    "verifier",
    "verifier_sha256",
    "fixtures_sha256",
)
TIMING_FIELDS = {
    "decision_from_onset_ms",
    "decoder_processing_ms",
    "max_decoder_call_ms",
}
ROOM_CHECKS = (
    "opt_in",
    "speaker_interrupted",
    "unaddressed_question",
    "answer_from_pixels",
    "local_correction",
    "local_suggestion_review",
    "question_verifier",
    "cross_check",
    "revocation_clears_suggestions",
    "escape_cleared",
    "capture_closed",
)
GGUF_CHECKS = (
    "spotter",
    "question_verifier",
    "cross_check",
    "synthesized_reply",
    "speaker_aborted",
    "stop_flag_clear_after_cutoff",
    "exact_unaddressed_question",
    "one_new_turn",
    "ocr_answer",
)


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def is_frame_time(value, minimum=0):
    return type(value) is int and minimum <= value <= 8000 and value % FRAME_MS == 0


def is_text(value):
    return isinstance(value, str) and bool(value.strip())


def audit_trial(row, trial):
    expected = trial.phrase if trial.category == "question" else None
    metadata = {**vars(trial), "expected": expected}
    label = trial.id
    require(
        isinstance(row, dict)
        and all(key in row and row[key] == value for key, value in metadata.items()),
        f"{label}: metadata disagrees with corpus",
    )
    require(is_sha256(row.get("pcm_sha256")), f"{label}: invalid PCM SHA-256")
    onset = row.get("onset_audio_ms")
    require(
        "onset_audio_ms" in row and (onset is None or is_frame_time(onset, FRAME_MS)),
        f"{label}: invalid onset timing",
    )

    result = row.get("result")
    require(isinstance(result, dict), f"{label}: missing decoder result")
    fields = {"status", "transcript", "automatic", "manual_review"}
    if onset is not None:
        fields |= TIMING_FIELDS
    if "suggestion" in result:
        fields.add("suggestion")
    require(result.keys() == fields, f"{label}: unexpected result fields")
    transcript = result["transcript"]
    require(transcript is None or is_text(transcript), f"{label}: invalid transcript")
    if onset is None:
        require(transcript is None, f"{label}: transcript without onset")
        status = "no_onset"
    else:
        decision = result["decision_from_onset_ms"]
        processing = result["decoder_processing_ms"]
        longest = result["max_decoder_call_ms"]
        require(
            (is_frame_time(decision) or decision is None and transcript is None)
            and number(processing)
            and number(longest, high=processing),
            f"{label}: invalid decoder timings",
        )
        if transcript is None:
            status = "rejected"
        elif expected is None:
            status = "false_accept"
        else:
            status = "exact" if transcript == expected else "mismatch"
    require(result["status"] == status, f"{label}: status disagrees with transcript")
    if "suggestion" in result:
        require(
            status == "rejected"
            and result["decision_from_onset_ms"] is not None
            and is_text(result["suggestion"]),
            f"{label}: invalid manual-review suggestion",
        )
    derived = score(result, expected)
    require(derived == result, f"{label}: trial scores disagree with reported text")
    return {**row, "result": derived}


def audit_report(report, candidate):
    require(isinstance(report, dict), "invalid report envelope")
    require(report.get("candidate") == candidate, f"expected {candidate} report")
    require(
        is_text(report.get("platform"))
        and report.get("synthetic") is True
        and is_text(report.get("model")),
        "unexpected platform, source or model",
    )
    for field, expected in (
        ("sample_rate", RATE),
        ("frame_ms", FRAME_MS),
        ("preroll_ms", PREROLL_MS),
    ):
        require(
            type(report.get(field)) is int and report[field] == expected,
            f"invalid {field}",
        )
    for field in ("decoder_sha256", "model_sha256", "fixtures_sha256"):
        require(is_sha256(report.get(field)), f"invalid {field}")

    # Reports generated before the cross-check flag can only be baseline evidence.
    cross_check = report.get("cross_check", False if candidate == "baseline" else None)
    require(type(cross_check) is bool, "invalid cross-check flag")
    if candidate == "baseline":
        require(
            not cross_check and report["decoder_sha256"] == BASELINE_SHA256,
            f"unexpected baseline configuration for {BASELINE_SOURCE}",
        )
    verifier, verifier_sha256 = report["verifier"], report["verifier_sha256"]
    require(
        is_text(verifier)
        and is_sha256(verifier_sha256)
        or verifier is None
        and verifier_sha256 is None
        and not cross_check,
        "invalid verifier identity",
    )

    trials, rows = corpus(), report.get("trials")
    require(isinstance(rows, list) and len(rows) == len(trials), "wrong trial count")
    rows = [audit_trial(row, trial) for row, trial in zip(rows, trials, strict=True)]
    summary = summarize(rows)
    require(
        matching(summary, report.get("summary")), "summary disagrees with trial rows"
    )
    return {**report, "trials": rows, "summary": summary, "cross_check": cross_check}


def compare_runs(before, after):
    for field in PAIR_FIELDS:
        require(before[field] == after[field], f"{field} differs between runs")

    question_transitions = Counter()
    control_transitions = Counter()
    for old, new in zip(before["trials"], after["trials"], strict=True):
        for field in ("pcm_sha256", "onset_audio_ms"):
            require(
                old[field] == new[field], f"{old['id']}: {field} differs between runs"
            )
        transitions = (
            question_transitions
            if old["category"] == "question"
            else control_transitions
        )
        transitions[old["result"]["automatic"], new["result"]["automatic"]] += 1

    return {
        "question_transitions": [
            {"before": old, "after": new, "trials": count}
            for (old, new), count in sorted(question_transitions.items())
        ],
        "control_transitions": [
            {"before": old, "after": new, "trials": count}
            for (old, new), count in sorted(control_transitions.items())
        ],
    }


def read_report(path, candidate):
    raw = path.read_bytes()
    report = audit_report(parse(raw.decode("utf-8-sig")), candidate)
    details = {
        "report_sha256": hashlib.sha256(raw).hexdigest(),
        "decoder_sha256": report["decoder_sha256"],
        "cross_check": report["cross_check"],
        "summary": report["summary"],
    }
    return report, details


def audit_pair(baseline_path, candidate_path, strict_path=None):
    before, baseline_details = read_report(baseline_path, "baseline")
    after, current_details = read_report(candidate_path, "current")
    require(not after["cross_check"], "the current report must use ordinary review")
    report = {
        **{field: before[field] for field in PAIR_FIELDS},
        "sample_rate": RATE,
        "baseline": baseline_details,
        "current": current_details,
        "current_vs_baseline": compare_runs(before, after),
    }
    if strict_path is not None:
        strict, strict_details = read_report(strict_path, "current")
        require(strict["cross_check"], "the strict report must use cross-check")
        require(
            strict["decoder_sha256"] == after["decoder_sha256"],
            "decoder source differs between ordinary and strict review",
        )
        report.update(
            strict=strict_details,
            strict_vs_baseline=compare_runs(before, strict),
            strict_vs_current=compare_runs(after, strict),
        )
    return report


def evidence_pairs(root):
    directory = root / EVIDENCE
    suffixes = {
        path.name.removeprefix(f"{kind}-")
        for kind in ("baseline", "current", "strict")
        for path in directory.glob(f"{kind}-*.json")
    }
    for suffix in sorted(suffixes):
        baseline, current, strict = (
            directory / f"{kind}-{suffix}" for kind in ("baseline", "current", "strict")
        )
        yield baseline, current, strict if strict.exists() else None


def audit_room(rows, platform, browser, *, direct=False):
    require(isinstance(rows, list) and len(rows) == 3, "expected three room runs")
    for index, row in enumerate(rows, 1):
        label = f"room run {index}"
        require(
            isinstance(row, dict)
            and row.get("platform") == platform
            and row.get("browser") == browser
            and row.get("hardware") is False
            and "failed" not in row,
            f"{label}: expected simulated {browser} on {platform}",
        )
        require(
            row.get("direct_questions", False) is direct,
            f"{label}: direct question mode",
        )
        for field in ROOM_CHECKS:
            expected = not direct if field == "cross_check" else True
            require(row.get(field) is expected, f"{label}: {field} must be {expected}")
    return {"browser": browser, "runs": len(rows)}


def audit_gguf(report, *, direct=False):
    rates = (16000, RATE)
    trials = report.get("trials")
    require(
        isinstance(trials, list) and len(trials) == len(rates),
        "expected two GGUF trials",
    )
    timings = []
    for rate, row in zip(rates, trials, strict=True):
        label = f"GGUF trial at {rate} Hz"
        require(
            isinstance(row, dict)
            and type(row.get("rate")) is int
            and row["rate"] == rate
            and row.get("provider") == "local GGUF"
            and "failed" not in row,
            f"{label}: expected the matching sample rate and local GGUF provider",
        )
        require(
            row.get("direct_questions", False) is direct,
            f"{label}: direct question mode",
        )
        for field in GGUF_CHECKS:
            expected = not direct if field == "cross_check" else True
            require(row.get(field) is expected, f"{label}: {field} must be {expected}")
        require(
            type(row.get("poll_ms")) is int and row["poll_ms"] == FRAME_MS,
            f"{label}: invalid poll_ms",
        )
        for field in ("startup_ms", "onset_to_observed_abort_ms"):
            require(
                number(row.get(field)) and row[field] > 0,
                f"{label}: invalid {field}",
            )
        timings.append(
            {
                field: row[field]
                for field in (
                    "rate",
                    "startup_ms",
                    "onset_to_observed_abort_ms",
                    "poll_ms",
                )
            }
        )
    return {"trials": timings}


def audit_cost(report):
    boundaries = ["arm", "disarm"] * 6
    require(
        report.get("boundaries") == boundaries,
        "expected six alternating arm/disarm boundaries",
    )
    require(
        type(report.get("input_rate_hz")) is int and report["input_rate_hz"] == RATE,
        f"expected {RATE} Hz input",
    )
    summaries = {}
    for mode in ("baseline", "current"):
        worker = report.get(mode)
        require(isinstance(worker, dict), f"missing {mode} worker timings")
        samples = worker.get("first_frame_worker_ms")
        require(
            isinstance(samples, list)
            and len(samples) == len(boundaries)
            and all(number(sample) for sample in samples),
            f"{mode}: invalid first-frame worker samples",
        )
        summary = {"median_ms": median(samples), "max_ms": max(samples)}
        require(
            all(matching(value, worker.get(field)) for field, value in summary.items()),
            f"{mode}: worker timing summary disagrees with samples",
        )
        summaries[mode] = summary
    require(
        all(
            summaries["current"][field] < value
            for field, value in summaries["baseline"].items()
        ),
        "current worker median and maximum must be lower than baseline",
    )
    return {"input_rate_hz": RATE, "samples_per_run": len(boundaries), **summaries}


def audit_proofs(root):
    proofs, failures = {}, {}
    required = root.resolve() == ROOT
    for platform, browser in (("Linux", "Chromium"), ("Windows", "Edge")):
        for kind in ("room", "gguf", "cost"):
            relative = EVIDENCE / f"{kind}-{platform.lower()}.json"
            name = relative.as_posix()
            try:
                raw = (root / relative).read_bytes()
                report = parse(raw.decode("utf-8-sig"))
                if kind == "room":
                    summary = audit_room(report, platform, browser)
                else:
                    require(
                        isinstance(report, dict)
                        and report.get("platform") == platform
                        and report.get("hardware") is False
                        and "failed" not in report,
                        f"expected simulated {platform} {kind} evidence",
                    )
                    summary = (
                        audit_gguf(report) if kind == "gguf" else audit_cost(report)
                    )
                proofs[name] = {
                    "report_sha256": hashlib.sha256(raw).hexdigest(),
                    "platform": platform,
                    "hardware": False,
                    **summary,
                }
            except FileNotFoundError:
                if required:
                    failures[name] = "evidence file is missing"
            except (OSError, ValueError) as error:
                failures[name] = str(error)
    return proofs, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="root containing evidence"
    )
    parser.add_argument(
        "--pair", type=Path, nargs=2, action="append", metavar=("BASELINE", "CURRENT")
    )
    parser.add_argument(
        "--strict-pair",
        type=Path,
        nargs=3,
        action="append",
        metavar=("BASELINE", "CURRENT", "STRICT"),
    )
    parser.add_argument("--output", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args()

    explicit_pairs = [*(args.pair or ()), *(args.strict_pair or ())]
    pairs = explicit_pairs or list(evidence_pairs(args.root))
    reports, failures = [], {}
    for pair in pairs:
        try:
            reports.append(audit_pair(*pair))
        except (OSError, ValueError, KeyError) as error:
            failures[" / ".join(str(path) for path in pair if path is not None)] = str(
                error
            )
    if not pairs:
        failures["reports"] = f"no report pairs found under {args.root / EVIDENCE}"

    local_proofs = {}
    if not explicit_pairs:
        proofs, proof_failures = audit_proofs(args.root)
        local_proofs["proofs"] = proofs
        failures.update(proof_failures)

    result = json.dumps(
        {
            "ok": not failures,
            "baseline_source": BASELINE_SOURCE,
            "reports": reports,
            **local_proofs,
            "failures": failures,
        },
        indent=2,
        allow_nan=False,
    )
    if args.output is None:
        print(result)
    else:
        args.output.write_text(result + "\n", encoding="utf-8")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
