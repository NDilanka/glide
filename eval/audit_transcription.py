"""Check synthetic and attended speech measurements without running a decoder."""

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_development import matching, parse, require
from voice.bench_questions import FRAME_MS, PREROLL_MS, corpus, summarize
from voice.followup import _question_text

EVIDENCE = Path("evidence/transcription")
PLATFORMS = ("Linux", "Windows")
REPORT_KINDS = ("paired", "single", "verified", "whisper", "crosscheck")
WHISPER_VERIFIER = "ggml-base.en-q5_1.bin"
BASELINE_SOURCE = "245220c:voice/followup.py"
# SHA-256 of the Git blob contents, pinned for archives without repository history.
BASELINE_SHA256 = "4f59de090b8e9b404c4a4b1c827c8092b84f00bd6ee7789c63a1ae79bc824390"
DECODER_TIMINGS = {
    "decision_from_onset_ms",
    "decoder_processing_ms",
    "max_decoder_call_ms",
}
REPLAY_METADATA = ("model", "sample_rate", "frame_ms", "preroll_ms", "fixtures_sha256")


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def is_frame_time(value):
    return type(value) is int and value >= 0 and value % FRAME_MS == 0


def audit_result(result, onset, expected, label, *, allow_suggestion=False):
    require(isinstance(result, dict), f"{label}: fields")
    fields = {"status", "transcript"}
    if onset is not None:
        fields |= DECODER_TIMINGS
    if allow_suggestion and "suggestion" in result:
        fields.add("suggestion")
    require(result.keys() == fields, f"{label}: fields")
    transcript = result["transcript"]
    require(
        transcript is None or isinstance(transcript, str) and transcript.strip(),
        f"{label}: invalid transcript",
    )
    if onset is None:
        require(transcript is None, f"{label}: transcript without onset")
        status = "no_onset"
    else:
        decision = result["decision_from_onset_ms"]
        processing = result["decoder_processing_ms"]
        longest_call = result["max_decoder_call_ms"]
        require(
            (is_frame_time(decision) or decision is None and transcript is None)
            and type(processing) in (int, float)
            and type(longest_call) in (int, float)
            and 0 <= longest_call <= processing < math.inf,
            f"{label}: invalid decoder timings",
        )
        if transcript is None:
            status = "rejected"
        elif expected is None:
            status = "false_accept"
        else:
            status = "exact" if transcript == expected else "mismatch"
    require(result["status"] == status, f"{label}: status should be {status}")
    suggestion = result.get("suggestion")
    if suggestion is not None:
        require(
            status == "rejected"
            and isinstance(suggestion, str)
            and _question_text(suggestion),
            f"{label}: suggestion must be a question on a rejected trial",
        )
    return {**result, "status": status}


def audit_report(data, platform, *, kind="paired"):
    require(isinstance(data, dict), "invalid report envelope")
    require(
        data.get("platform") == platform
        and data.get("synthetic") is True
        and isinstance(data.get("model"), str)
        and data["model"].strip(),
        "unexpected platform, source or model",
    )
    rate = data.get("sample_rate")
    require(
        type(rate) is int
        and rate in (16000, 44100, 48000)
        and matching(FRAME_MS, data.get("frame_ms"))
        and matching(PREROLL_MS, data.get("preroll_ms")),
        "invalid replay sample rate or frame settings",
    )
    require(is_sha256(data.get("fixtures_sha256")), "invalid fixture SHA-256")
    baseline = data.get("baseline_sha256")
    require(
        baseline == BASELINE_SHA256
        and kind != "single"
        or baseline is None
        and kind != "paired",
        f"baseline SHA-256 disagrees with {BASELINE_SOURCE}",
    )
    verifier = data.get("verifier")
    require(
        data.get("cross_check", False) is (kind == "crosscheck"),
        "incorrect cross-check mode",
    )
    if kind == "crosscheck":
        require(baseline is None, "unexpected baseline")
        require(
            verifier in (WHISPER_VERIFIER, "glide-wcpp-base.en-q5_1.bin"),
            "unexpected Whisper verifier",
        )
    elif kind == "verified":
        require(isinstance(verifier, str) and verifier.strip(), "missing verifier name")
    elif kind == "whisper":
        require(verifier == WHISPER_VERIFIER, "unexpected Whisper verifier")
    elif kind == "single":
        require(
            "verifier" in data and verifier is None,
            "single replay requires a null verifier",
        )
    names = ("current", "baseline") if baseline is not None else ("current",)
    trials = corpus("all")
    rows = data.get("trials")
    require(isinstance(rows, list) and len(rows) == len(trials), "wrong trial count")
    checked = []
    suggestions = dict.fromkeys(("exact", "mismatch", "control"), 0)
    for row, trial in zip(rows, trials, strict=True):
        expected = trial.phrase if trial.category == "question" else None
        metadata = {**vars(trial), "expected": expected}
        require(
            isinstance(row, dict)
            and all(
                key in row and row[key] == value for key, value in metadata.items()
            ),
            f"{trial.id}: metadata disagrees with corpus",
        )
        require(is_sha256(row.get("pcm_sha256")), f"{trial.id}: invalid PCM SHA-256")
        onset = row.get("onset_audio_ms")
        require(
            "onset_audio_ms" in row
            and (onset is None or is_frame_time(onset) and onset > 0),
            f"{trial.id}: invalid onset timing",
        )
        require(("baseline" in row) == (baseline is not None), f"{trial.id}: baseline")
        results = {
            name: audit_result(
                row.get(name),
                onset,
                expected,
                f"{trial.id}/{name}",
                allow_suggestion=kind in {"verified", "whisper", "crosscheck"}
                and name == "current",
            )
            for name in names
        }
        suggestion = results["current"].get("suggestion")
        if suggestion is not None:
            if expected is None:
                suggestions["control"] += 1
            else:
                suggestions["exact" if suggestion == expected else "mismatch"] += 1
        checked.append({**metadata, "onset_audio_ms": onset, **results})
    summary = summarize(checked, names)
    require(
        matching(summary, data.get("summary")), "summary disagrees with trial results"
    )
    return {
        "platform": platform,
        **{key: data[key] for key in REPLAY_METADATA},
        "baseline_sha256": baseline,
        **({"verifier": verifier} if kind != "paired" else {}),
        "summary": summary,
        **(
            {"suggestions": suggestions}
            if kind in {"verified", "whisper", "crosscheck"}
            else {}
        ),
    }


def audit_same_replay(paired, other):
    for key in REPLAY_METADATA:
        require(paired[key] == other[key], f"{key} differs from paired replay")
    for before, after in zip(paired["trials"], other["trials"], strict=True):
        for key in ("pcm_sha256", "onset_audio_ms"):
            require(
                before[key] == after[key],
                f"{before['id']}: {key} differs from paired replay",
            )


def audit_attended(data):
    """Check internal consistency only. The local comparison discards the words."""
    expected = {
        "protocol": "conversation_check",
        "version": 2,
        "platform": "Windows",
        "status": "completed",
        "score_questions": True,
        "complete": True,
        "control_only": False,
        "echo_available": True,
    }
    has_drafts = isinstance(data, dict) and data.get("version") == 3
    if has_drafts:
        require(type(data.get("cross_check")) is bool, "missing cross-check mode")
        expected.update(version=3, cross_check=data["cross_check"])
    require(
        isinstance(data, dict)
        and data.keys() == expected.keys() | {"passed", "trials"}
        and all(matching(value, data[k]) for k, value in expected.items()),
        "invalid attended report",
    )
    rows = data["trials"]
    require(isinstance(rows, list) and len(rows) == 3, "expected three questions")
    flags = {
        "control",
        "yielded",
        "followup",
        "unheard",
        "explicit_stop",
        "playback_pending_before_cutoff",
        "matched_exact",
    }
    counts = {
        "trial",
        "capture_frames",
        "signal_frames",
        "filtered_frames",
        "gaps",
        "device_overflow_gaps",
        "device_status_gaps",
        "queue_full_gaps",
        "max_queue_wait_ms",
        "max_worker_ms",
        "input_rate_hz",
    }
    times = {"cue_ms", "yield_detection_ms", "followup_ms"}
    metrics = {"primary_exact", "primary_confident", "verifier_exact"}
    for index, row in enumerate(rows, start=1):
        require(isinstance(row, dict), "invalid observation")
        extra = metrics if row.keys() & metrics else set()
        if has_drafts:
            require("draft_exact" in row, "missing draft score")
            draft = row["draft_exact"]
            require(
                draft is None or type(draft) is bool and row.get("unheard") is True,
                "invalid draft score",
            )
            row = {k: v for k, v in row.items() if k != "draft_exact"}
        require(
            row.keys()
            == flags | counts | times | extra | {"peak_dbfs", "speaker_report"}
            and all(
                type(row[k]) is bool or (k == "verifier_exact" and row[k] is None)
                for k in extra
            )
            and all(type(row[k]) is bool for k in flags)
            and all(type(row[k]) is int and row[k] >= 0 for k in counts)
            and all(
                row[k] is None or type(row[k]) is int and row[k] >= 0 for k in times
            )
            and type(row["peak_dbfs"]) in (float, int)
            and row["trial"] == index
            and not row["control"]
            and row["speaker_report"]
            in ("went_quiet", "kept_speaking", "skip_mistimed"),
            f"invalid attended observation {index}",
        )
        require(
            row["yielded"] == (row["yield_detection_ms"] is not None)
            and (not row["matched_exact"] or row["followup"])
            and not (row["followup"] and row["unheard"])
            and (row["followup"] or row["unheard"]) == (row["followup_ms"] is not None)
            and (
                row["followup_ms"] is None
                or row["yielded"]
                and row["followup_ms"] <= 5000
            ),
            f"inconsistent recognition on question {index}",
        )
    passed = all(
        row["matched_exact"]
        and row["cue_ms"] is not None
        and not row["explicit_stop"]
        and not row["gaps"]
        and row["speaker_report"] == "went_quiet"
        for row in rows
    )
    require(data["passed"] is passed, "inconsistent attended pass flag")
    comparison = {}
    if any("primary_exact" in row for row in rows):
        comparison = {
            key: {
                "measured": sum(row.get(key) is not None for row in rows),
                "true": sum(row.get(key) is True for row in rows),
            }
            for key in sorted(metrics)
        }
    if has_drafts:
        comparison.update(
            cross_check=data["cross_check"],
            drafts=sum(row["draft_exact"] is not None for row in rows),
            exact_drafts=sum(row["draft_exact"] is True for row in rows),
        )
    return {
        **comparison,
        "trials": len(rows),
        "yielded": sum(row["yielded"] for row in rows),
        "heard_quiet": sum(row["speaker_report"] == "went_quiet" for row in rows),
        "accepted": sum(row["followup"] for row in rows),
        "exact": sum(row["matched_exact"] for row in rows),
        "gaps": sum(row["gaps"] for row in rows),
        "passed": passed,
    }


def audit(root=ROOT):
    reports, failures, paired = {}, {}, {}
    for platform in PLATFORMS:
        for kind in REPORT_KINDS:
            path = EVIDENCE / f"{kind}-{platform.lower()}.json"
            name = path.as_posix()
            try:
                raw = (root / path).read_bytes()
                data = parse(raw.decode("utf-8-sig"))
                summary = audit_report(data, platform, kind=kind)
                if kind == "paired":
                    paired[platform] = data
                else:
                    require(
                        platform in paired, "no valid paired replay for this platform"
                    )
                    audit_same_replay(paired[platform], data)
                reports[name] = {"sha256": hashlib.sha256(raw).hexdigest(), **summary}
            except FileNotFoundError:
                if kind == "paired":
                    failures[name] = "evidence file is missing"
            except (OSError, ValueError, KeyError, OverflowError) as error:
                failures[name] = str(error)

    for path in sorted((root / EVIDENCE).glob("attended-*.json")):
        name = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
            scores = audit_attended(parse(raw.decode("utf-8-sig")))
            reports[name] = {"sha256": hashlib.sha256(raw).hexdigest(), **scores}
        except (OSError, ValueError, KeyError, OverflowError) as error:
            failures[name] = str(error)

    comparison = None
    if len(paired) == len(PLATFORMS):
        linux, windows = (paired[platform] for platform in PLATFORMS)
        different = [
            left["id"]
            for left, right in zip(linux["trials"], windows["trials"], strict=True)
            if left["pcm_sha256"] != right["pcm_sha256"]
        ]
        same_fixture = linux["fixtures_sha256"] == windows["fixtures_sha256"]
        if same_fixture != (not different):
            failures["cross_platform_pcm"] = (
                "fixture and trial PCM hash comparisons disagree"
            )
        comparison = {
            "same_fixture_sha256": same_fixture,
            "matching_pcm_trials": len(linux["trials"]) - len(different),
            "differing_pcm_trials": different,
        }
    return {
        "ok": not failures,
        "baseline_source": BASELINE_SOURCE,
        "reports": reports,
        "cross_platform_pcm": comparison,
        "failures": failures,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="root containing the evidence"
    )
    result = audit(parser.parse_args().root)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
