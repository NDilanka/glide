"""Check steering evidence integrity, including unsuccessful physical trials without running models or opening devices."""

import argparse
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence" / "steering"

SPEAKERS = ("slt", "awb", "rms", "kal")
PACED_CASES = ("repair", "missing", "ambiguous", "negated")
COMPARISON_CASES = ("repair",) * 4 + ("simple",) * 2 + ("control",) * 4
SCORE_FLAGS = (
    "transcribed",
    "exact_words",
    "raw_transcript_intent_correct",
    "automatic_intent_correct",
    "automatic_target_emitted",
    "wrong_target_emitted",
)
ENGINES = {
    "vosk": SCORE_FLAGS,
    "direct_whisper": (*SCORE_FLAGS, "suggestion_offered"),
}
PANEL_CHECKS = (
    "follow_moved_label",
    "follow_missing_label_cleared",
    "typed_switch",
    "reference_circle",
    "note_and_clear",
    "unsafe_action_refused",
    "takeover_and_explicit_resume",
    "initial_mic_off",
    "monitor_refused",
    "repair_on_card",
    "repair_on_window",
    "view_change_revoked_and_resumed",
    "share_loss_stopped",
    "stopped_during_preview",
    "tracks_ended",
)
LOOPBACK_CHECKS = (
    "pcm_verified",
    "png_verified",
    "pcm_while_answering",
    "barge_in_cancel",
    "grounded_final",
)
MOTION_TIMINGS = (
    "scene_change_to_first_motion_ms",
    "scene_change_to_arrival_ms",
    "key_dispatch_to_observed_pause_ms",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(data, expected, section):
    require(
        isinstance(data, dict) and data.keys() == set(expected),
        f"unexpected {section} fields",
    )


def count(value):
    return type(value) is int and value >= 0


def duration(value):
    return (
        type(value) is int or type(value) is float and math.isfinite(value)
    ) and value >= 0


def read_json(text):
    def unique_fields(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "duplicate JSON field")
        return data

    def finite_float(text):
        value = float(text)
        require(math.isfinite(value), "nonfinite JSON number")
        return value

    return json.loads(
        text,
        object_pairs_hook=unique_fields,
        parse_float=finite_float,
        parse_constant=finite_float,
    )


def paced(data):
    fields(
        data,
        (
            "cases",
            "incomplete_trials",
            "latency_from_replay_start",
            "ocr_verified",
            "passed",
            "voices",
            "worker_closed",
        ),
        "paced",
    )
    require(
        type(data["voices"]) is int and data["voices"] == len(SPEAKERS),
        "unexpected paced voice count",
    )
    require(
        all(data[key] is True for key in ("ocr_verified", "passed", "worker_closed")),
        "paced replay did not pass with OCR and a closed worker",
    )
    require(
        count(data["incomplete_trials"]) and data["incomplete_trials"] == 0,
        "passed paced replay includes incomplete trials",
    )
    cases = data["cases"]
    fields(cases, PACED_CASES, "paced cases")
    for name, case in cases.items():
        fields(
            case,
            ("trials", "passed", "wrong_preview_turns", "false_finals"),
            "paced case",
        )
        require(
            all(count(value) for value in case.values()), "invalid paced case count"
        )
        require(
            case["trials"] == case["passed"] == data["voices"],
            "passed paced replay is missing successful trials",
        )
        require(
            case["wrong_preview_turns"] <= case["trials"] and case["false_finals"] == 0,
            "paced preview or final counts conflict with successful trials",
        )
        if name in ("repair", "ambiguous"):
            require(
                case["wrong_preview_turns"] == 0,
                "paced preview conflicts with case pass",
            )

    total = sum(case["trials"] for case in cases.values())
    repairs = cases["repair"]["passed"]
    timings = data["latency_from_replay_start"]
    fields(timings, ("partial", "preview", "final"), "paced latency")
    for kind, timing in timings.items():
        fields(
            timing,
            ("samples", "audio_p50_ms", "audio_max_ms", "wall_p50_ms", "wall_max_ms"),
            "paced timing",
        )
        samples = timing["samples"]
        require(
            count(samples)
            and repairs <= samples <= (total if kind == "partial" else repairs),
            "paced latency sample count conflicts with trials",
        )
        audio_p50, audio_max, wall_p50, wall_max = (
            timing[key]
            for key in ("audio_p50_ms", "audio_max_ms", "wall_p50_ms", "wall_max_ms")
        )
        require(
            all(
                duration(value) for value in (audio_p50, audio_max, wall_p50, wall_max)
            ),
            "invalid paced latency",
        )
        median_step = 50 if samples % 2 else 25
        require(
            50 <= audio_p50 <= audio_max
            and audio_p50 % median_step == audio_max % 50 == 0,
            "invalid paced audio clock or frame size",
        )
        require(
            audio_p50 <= wall_p50 <= wall_max and audio_max <= wall_max,
            "paced wall latency precedes consumed audio or exceeds its maximum",
        )
    require(
        all(
            timings["preview"][key] <= timings["final"][key]
            for key in ("audio_p50_ms", "audio_max_ms", "wall_p50_ms", "wall_max_ms")
        ),
        "final timing precedes the paired repair preview",
    )
    return {
        "source": "synthetic paced replay",
        "voices": len(SPEAKERS),
        "trials": total,
        "passed_trials": sum(case["passed"] for case in cases.values()),
        "wrong_preview_turns": sum(
            case["wrong_preview_turns"] for case in cases.values()
        ),
        "false_finals": sum(case["false_finals"] for case in cases.values()),
        "latency_from_replay_start": timings,
    }


def _check_score(score, expected_flags, control):
    fields(score, expected_flags, "comparison score")
    require(
        all(type(value) is bool for value in score.values()),
        "nonboolean comparison flag",
    )
    transcribed = score["transcribed"]
    emitted = score["automatic_target_emitted"]
    correct = score["automatic_intent_correct"]
    wrong = score["wrong_target_emitted"]
    require(
        transcribed
        or (
            not score["exact_words"]
            and not emitted
            and score["raw_transcript_intent_correct"] is control
        ),
        "comparison outcomes conflict with absent transcription",
    )
    require(not wrong or emitted, "wrong comparison target without an emitted target")
    require(
        not score.get("suggestion_offered") or (transcribed and not emitted),
        "comparison suggestion conflicts with automatic delivery",
    )
    if control:
        require(wrong == emitted and correct != emitted, "impossible control outcome")
    else:
        require(not correct or (emitted and not wrong), "impossible positive outcome")


def comparison(data):
    digests = ("pcm_sha256", "ocr_png_sha256", "vosk_sha256", "whisper_sha256")
    fields(
        data,
        (
            "synthetic",
            "sample_rate",
            "frame_ms",
            "ocr_labels",
            "summary",
            "trials",
            *digests,
        ),
        "comparison",
    )
    require(data["synthetic"] is True, "comparison receipt lacks synthetic provenance")
    for key, expected in (("sample_rate", 24000), ("frame_ms", 50), ("ocr_labels", 6)):
        require(
            type(data[key]) is int and data[key] == expected,
            "unexpected comparison fixture",
        )
    require(
        all(
            isinstance(data[key], str) and re.fullmatch(r"[0-9a-f]{64}", data[key])
            for key in digests
        ),
        "invalid comparison digest",
    )

    totals = {
        group: {
            "clips": 0,
            **{name: dict.fromkeys(flags, 0) for name, flags in ENGINES.items()},
        }
        for group in ("repair", "simple", "control", "all")
    }
    rows = data["trials"]
    require(
        isinstance(rows, list) and len(rows) == len(COMPARISON_CASES) * len(SPEAKERS),
        "incomplete comparison trial coverage",
    )
    seen = set()
    for row in rows:
        fields(row, ("case", "group", "speaker", *ENGINES), "comparison trial")
        case, group, speaker = row["case"], row["group"], row["speaker"]
        require(
            type(case) is int
            and 1 <= case <= len(COMPARISON_CASES)
            and group == COMPARISON_CASES[case - 1]
            and speaker in SPEAKERS,
            "unexpected comparison trial identity",
        )
        require((case, speaker) not in seen, "duplicate comparison trial")
        seen.add((case, speaker))

        for name, flags in ENGINES.items():
            _check_score(row[name], flags, group == "control")
        for bucket in (totals[group], totals["all"]):
            bucket["clips"] += 1
            for name, flags in ENGINES.items():
                for flag in flags:
                    bucket[name][flag] += row[name][flag]

    summary = data["summary"]
    fields(summary, totals, "comparison summary")
    for group, actual in summary.items():
        fields(actual, ("clips", *ENGINES), "comparison group summary")
        require(count(actual["clips"]), "invalid comparison clip count")
        for name, flags in ENGINES.items():
            fields(actual[name], flags, "comparison engine summary")
            require(
                all(count(value) for value in actual[name].values()),
                "invalid comparison summary count",
            )
    require(summary == totals, "comparison summary differs from trial rows")
    return {
        "source": "synthetic matched audio and OCR",
        "voices": len(SPEAKERS),
        "summary": totals,
    }


def panel(data):
    metadata = {"synthetic", "browser", "errors", "escape_to_checked_ms"}
    required = metadata | set(PANEL_CHECKS)
    require(isinstance(data, dict) and required <= data.keys(), "missing panel fields")
    require(data["synthetic"] is True, "panel receipt lacks synthetic provenance")
    for key in PANEL_CHECKS:
        require(data[key] is True, f"panel check failed for {key}")
    browser = data["browser"]
    require(
        isinstance(browser, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", browser),
        "invalid panel browser version",
    )
    require(count(data["errors"]) and data["errors"] == 0, "panel reported errors")
    require(duration(data["escape_to_checked_ms"]), "invalid panel Escape latency")
    extra = data.keys() - required
    require(
        all(type(data[key]) is bool for key in extra),
        "nonboolean additional panel field",
    )
    return {
        "source": "synthetic browser fixture",
        "checks": len(PANEL_CHECKS),
        "additional_flags": len(extra),
        "additional_true_flags": sum(data[key] for key in extra),
        "escape_to_checked_ms": data["escape_to_checked_ms"],
    }


def motion(data):
    counts = (
        "seed",
        "scheduled",
        "passed",
        "arrival_radius_source_px",
        "scene_clicks",
        "late_replies_without_motion",
        "in_motion_takeovers",
    )
    fields(
        data,
        ("synthetic", "single_cpu_affinity", "failures", *counts, *MOTION_TIMINGS),
        "motion",
    )
    require(
        data["synthetic"] is True and data["single_cpu_affinity"] is True,
        "motion receipt lacks synthetic single-CPU provenance",
    )
    require(all(count(data[key]) for key in counts), "invalid motion count")
    require(
        data["seed"] == 20261216
        and data["scheduled"] == 12
        and data["arrival_radius_source_px"] == 8,
        "unexpected motion fixture",
    )
    require(
        data["passed"] == data["scheduled"] and data["failures"] == [],
        "motion fixture did not complete every trial",
    )
    require(
        data["late_replies_without_motion"]
        == data["passed"]
        == data["in_motion_takeovers"],
        "motion stale-reply or takeover coverage differs from passed trials",
    )
    require(data["scene_clicks"] == 0, "motion fixture reported scene clicks")

    timings = {key: data[key] for key in MOTION_TIMINGS}
    for timing in timings.values():
        fields(timing, ("p50", "p95"), "motion timing")
        require(
            duration(timing["p50"])
            and duration(timing["p95"])
            and timing["p50"] <= timing["p95"],
            "invalid motion latency percentiles",
        )
    require(
        all(
            timings["scene_change_to_first_motion_ms"][p]
            <= timings["scene_change_to_arrival_ms"][p]
            for p in ("p50", "p95")
        ),
        "motion arrival precedes the first movement",
    )
    return {
        "source": "synthetic rendered-screen motion fixture",
        **{key: data[key] for key in counts},
        "single_cpu_affinity": data["single_cpu_affinity"],
        **timings,
    }


def loopback(data):
    fields(data, ("transport", "passed", *LOOPBACK_CHECKS), "loopback")
    require(data["transport"] == "loopback WebSocket", "unexpected loopback transport")
    require(
        all(data[key] is True for key in ("passed", *LOOPBACK_CHECKS)),
        "loopback check failed",
    )
    return {"source": "synthetic loopback WebSocket", "checks": len(LOOPBACK_CHECKS)}


def confirmed(data):
    fields(
        data,
        ("synthetic", "paced", "pcm_sha256", "whisper_sha256", "summary", "trials"),
        "confirmed",
    )
    require(
        data["synthetic"] is True and data["paced"] is False, "expected unpaced replay"
    )
    require(
        isinstance(data["trials"], list) and len(data["trials"]) == 40,
        "missing verification trials",
    )
    for key in ("pcm_sha256", "whisper_sha256"):
        require(
            type(data[key]) is str and re.fullmatch("[a-f0-9]{64}", data[key]),
            "invalid comparison hash",
        )
    flags = (
        "ended",
        "exact_words",
        "accepted",
        "correct",
        "wrong_final",
        "suggested",
        "wrong_suggestion",
    )
    totals = {
        group: dict.fromkeys(("clips", *flags), 0)
        for group in ("simple", "repair", "control", "all")
    }
    seen = set()
    for row in data["trials"]:
        fields(row, ("case", "group", "speaker", *flags), "verification trial")
        case = row["case"]
        require(
            type(case) is int
            and 1 <= case <= len(COMPARISON_CASES)
            and row["speaker"] in SPEAKERS
            and row["group"] == COMPARISON_CASES[case - 1],
            "invalid verification trial",
        )
        key = (case, row["speaker"])
        require(key not in seen, "duplicate verification trial")
        seen.add(key)
        require(all(type(row[k]) is bool for k in flags), "invalid verification flag")
        require(
            not row["wrong_suggestion"] or row["suggested"],
            "wrong suggestion without suggestion",
        )
        require(not row["wrong_final"] or row["accepted"], "wrong final without label")
        if row["group"] == "control":
            require(
                row["accepted"] == row["wrong_final"],
                "control cannot have correct label",
            )
        if row["correct"]:
            require(
                row["ended"]
                and not row["wrong_final"]
                and row["accepted"] == (row["group"] != "control"),
                "impossible verified result",
            )
        for group in (row["group"], "all"):
            totals[group]["clips"] += 1
            for k in flags:
                totals[group][k] += int(row[k])
    fields(data["summary"], totals, "verification summary")
    for group, row in totals.items():
        fields(data["summary"][group], row, "verification totals")
        require(
            all(count(v) for v in data["summary"][group].values())
            and data["summary"][group] == row,
            "incorrect verification totals",
        )
    return {"source": "synthetic two-model replay", "summary": totals}


def physical(data, *, checked):
    fields(data, ("synthetic", "completed", "trials"), "physical speech")
    require(
        data["synthetic"] is False and data["completed"] is True,
        "expected completed physical run",
    )
    require(
        type(data["trials"]) is list and len(data["trials"]) == 3,
        "missing physical prompts",
    )
    flags = ("speech", "exact", "intent", "wrong_final", "redirected", "timeout")
    if checked:
        flags += ("suggestion", "suggested_correct")
    totals = dict.fromkeys(flags, 0)
    for row in data["trials"]:
        fields(row, (*flags, "elapsed_ms", "preview_ms"), "physical trial")
        require(all(type(row[k]) is bool for k in flags), "invalid physical flag")
        require(
            duration(row["elapsed_ms"])
            and (
                row["preview_ms"] is None
                or duration(row["preview_ms"])
                and row["preview_ms"] <= row["elapsed_ms"]
            ),
            "invalid physical timing",
        )
        require(
            not (row["intent"] and row["wrong_final"]), "conflicting physical targets"
        )
        if checked:
            require(
                not row["suggested_correct"] or row["suggestion"], "missing suggestion"
            )
        for k in totals:
            totals[k] += int(row[k])
    return {"source": "attended microphone", "trials": 3, **totals}


def audit(directory=EVIDENCE):
    result = {
        "scope": "receipt integrity only, including physical failures",
        "validated": {},
        "missing": [],
        "invalid": {},
    }
    fingerprints = {}
    for name, validator in (
        ("paced-linux.json", paced),
        ("paced-windows.json", paced),
        ("comparison-linux.json", comparison),
        ("comparison-windows.json", comparison),
        ("panel-linux.json", panel),
        ("panel-windows.json", panel),
        ("motion-linux.json", motion),
        ("motion-windows.json", motion),
        ("openai-loopback.json", loopback),
        ("openai-loopback-windows.json", loopback),
        ("confirmed-linux.json", confirmed),
        ("confirmed-windows.json", confirmed),
        ("guided-windows.json", lambda d: physical(d, checked=False)),
        ("checked-physical-windows.json", lambda d: physical(d, checked=True)),
    ):
        try:
            data = read_json((directory / name).read_text(encoding="utf-8-sig"))
            report = validator(data)
            if validator in (comparison, confirmed):
                host = name.split("-", 1)[1]
                fingerprint = data["pcm_sha256"], data["whisper_sha256"]
                require(
                    fingerprints.setdefault(host, fingerprint) == fingerprint,
                    "mismatched audio or Whisper model for this platform",
                )
            result["validated"][name] = report
        except FileNotFoundError:
            result["missing"].append(name)
        except OSError:
            result["invalid"][name] = "could not read evidence file"
        except (ValueError, RecursionError) as exc:
            result["invalid"][name] = str(exc)
    result["ok"] = not result["missing"] and not result["invalid"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE)
    result = audit(parser.parse_args().evidence_dir)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
