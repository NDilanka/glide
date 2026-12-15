"""Check saved dialogue measurements without a microphone or a model."""

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "evidence" / "conversation"


def report(name):
    return json.loads((ROOT / (name + ".json")).read_bytes())


def require(ok, label):
    if not ok:
        raise ValueError(label)


def physical():
    run = report("attended-windows")
    control, *questions = run["trials"]
    require(
        run["platform"] == "Windows"
        and run["complete"]
        and not run["passed"]
        and control["control"]
        and not control["yielded"]
        and control["speaker_report"] == "went_quiet",
        "original control discrepancy",
    )
    require(
        [t["trial"] for t in questions] == [1, 2, 3]
        and all(
            not t["control"]
            and t["yielded"]
            and not t["explicit_stop"]
            and t["input_rate_hz"] == 44100
            and not t["gaps"]
            and t["speaker_report"] == "went_quiet"
            and t["followup"]
            and not t["unheard"]
            and 0 < t["followup_ms"] <= 5000
            for t in questions
        ),
        "spoken attempts",
    )
    retry = report("control-windows")
    (silent,) = retry["trials"]
    require(
        retry["control_only"]
        and retry["complete"]
        and retry["passed"]
        and silent["cue_ms"] >= 4000
        and silent["control"]
        and not silent["gaps"]
        and not silent["yielded"]
        and not silent["explicit_stop"]
        and silent["playback_pending_before_cutoff"]
        and silent["speaker_report"] == "kept_speaking",
        "silent retry",
    )
    return {
        "silent_retry_passed": True,
        "original_control": "inconclusive",
        "audible_cutoffs": len(questions),
        "accepted_questions": len(questions),
        "median_ms_from_cutoff_to_question_event": statistics.median(
            t["followup_ms"] for t in questions
        ),
    }


def browser(row, host):
    return (
        row.get("platform") == host
        and row["hardware"] is False
        and all(
            row[key] is True
            for key in (
                "opt_in",
                "speaker_interrupted",
                "unaddressed_question",
                "answer_from_pixels",
                "escape_cleared",
                "capture_closed",
            )
        )
    )


def simulated(host):
    def local(name):
        return report(name + "-" + host.lower())

    activity = local("activity")
    require(
        activity["synthetic"]
        and len(activity["speech_onset_ms"]) == 27
        and all(t > 0 for t in activity["speech_onset_ms"].values())
        and len(activity["control_onset_ms"]) == 27
        and all(t is None for t in activity["control_onset_ms"].values())
        and activity["control_false_triggers"] == 0,
        "activity",
    )
    muted = local("yield")
    require(
        muted["platform"] == host
        and muted["job_stops"] == 0
        and muted["dc_rejected"]
        and muted["revoked_silences"] == muted["default_silences"] == 0
        and len(muted["trials"]) == 21
        and sum(t["human_track"] for t in muted["trials"]) == 15
        and all(
            t["human_track"] == (t["yield_ms"] is not None) for t in muted["trials"]
        ),
        "playback",
    )
    for source in ("dialog", "gguf"):
        dialog = local(source)
        if source == "gguf":
            require(
                all(
                    t["provider"] == "local GGUF" and t["spotter"]
                    for t in dialog["trials"]
                ),
                "full model",
            )
        require(
            dialog["platform"] == host
            and not dialog["hardware"]
            and [t["rate"] for t in dialog["trials"]] == [16000, 44100]
            and all(
                t[key] is True
                for t in dialog["trials"]
                for key in (
                    "speaker_aborted",
                    "stop_flag_clear_after_cutoff",
                    "exact_unaddressed_question",
                    "one_new_turn",
                    "ocr_answer",
                )
            ),
            "dialog",
        )
    require(browser(local("room"), host), "browser")
    repeat = local("repeat")
    require(
        len(repeat) >= 4 and all(browser(t, host) for t in repeat), "browser repeats"
    )
    return {"acoustic_hits": 27, "false_triggers": 0, "browser_repeats": len(repeat)}


if __name__ == "__main__":
    metrics = {"attended": physical()}
    for host in ("Linux", "Windows"):
        metrics[host] = simulated(host)
    questions = report("questions-linux")["trials"]
    require(len(questions) == 16, "question sweep")
    metrics["exact_in_sweep"] = sum(t["preroll_500_ms"] == "exact" for t in questions)
    print(json.dumps(metrics, indent=2))
