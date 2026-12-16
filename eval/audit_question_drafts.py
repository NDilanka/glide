"""Check Linux Parakeet question-draft receipts without loading models.

The unpaced receipt supplies aggregate counters. Its outcome partitions can be
checked against the fixture sizes, but individual transcript scores are unavailable.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from duplex.parakeet import _ASSETS
from eval.audit_generalization import ROOM_CHECKS
from eval.audit_steering import count, duration, fields, read_json, require
from eval.audit_transcription import audit_paced, is_sha256
from voice import bench_questions as frozen
from voice import check_generalization as general
from voice.question_verifier import PARAKEET_ID

EVIDENCE = ROOT / "evidence" / "review"
_REVISION = "84b478d541cdbf0c296a7ab5f1e20a6f8f998114"
_RUNTIME = "2.0.4"
_COHORTS = {
    "frozen16": (
        16000,
        {
            "original_questions": len(frozen.corpus("original")),
            "holdout_questions": len(frozen.QUESTIONS),
            "controls": len(frozen.CONTROLS),
        },
    ),
    "generalization44": (
        general.RATE,
        {"questions": len(general.QUESTIONS), "controls": len(general.CONTROLS)},
    ),
    "noise44": (general.RATE, {"questions": 9}),
}
_AUTOMATIC = ("exact", "accepted_wrong", "false_accept", "rejected")
_MANUAL = ("exact", "wrong", "offered", "none")
_DECODER = ("exact", "different", "not_decoded")
_PACED_FIELDS = (
    "trial",
    "yielded",
    "yield_to_decision_ms",
    "speaker_aborted",
    "explicit_stop",
    "followup",
    "pcm_sha256",
    "draft_exact",
    "stage_max_ms",
    "frames",
    "gaps",
    "queue_full_gaps",
    "device_overflow_gaps",
    "max_worker_ms",
    "max_queue_wait_ms",
    "max_simulated_callback_late_ms",
)


def _partition(data, keys, trials, section):
    fields(data, keys, section)
    require(
        all(count(value) for value in data.values()) and sum(data.values()) == trials,
        f"{section} counts do not partition the trials",
    )


def _group(data, trials, *, control, whole):
    sections = ("trials", "onsets", "automatic", "manual_review", "endpoint")
    fields(data, (*sections, "whole_clip") if whole else sections, "question group")
    require(
        count(data["trials"])
        and data["trials"] == trials
        and count(data["onsets"])
        and data["onsets"] <= trials,
        "unexpected trial or onset count",
    )
    automatic, manual, endpoint = (
        data[name] for name in ("automatic", "manual_review", "endpoint")
    )
    _partition(automatic, _AUTOMATIC, trials, "automatic outcomes")
    _partition(manual, _MANUAL, trials, "manual outcomes")
    _partition(endpoint, _DECODER, trials, "endpoint outcomes")
    if whole:
        _partition(data["whole_clip"], _DECODER, trials, "whole-clip outcomes")
        require(data["whole_clip"]["not_decoded"] == 0, "whole clip was not decoded")

    answers = trials - automatic["rejected"]
    require(answers == 0, "draft-only replay reports an automatic answer")
    if control:
        require(
            not (manual["exact"] or manual["wrong"]), "control has a question score"
        )
    else:
        require(manual["offered"] == 0, "question scored as a control")
    require(
        trials - manual["none"] <= trials - endpoint["not_decoded"] <= data["onsets"]
        and manual["wrong"] <= endpoint["different"],
        "drafts, decodes and onsets disagree",
    )
    return {
        "trials": trials,
        "exact_drafts": manual["exact"],
        "wrong_drafts": manual["wrong"],
        "control_drafts": manual["offered"],
        "abstentions": manual["none"],
        "automatic_answers": answers,
    }


def questions(data):
    fields(
        data,
        (
            "format_version",
            "synthetic",
            "paced",
            "score",
            "engine",
            "model_sha256",
            "model_revision",
            "sherpa_onnx_pin",
            "sherpa_onnx_version",
            "cohorts",
        ),
        "question receipt",
    )
    require(
        type(data["format_version"]) is int
        and data["format_version"] == 1
        and data["synthetic"] is True
        and data["paced"] is False
        and data["score"] is None
        and data["engine"] == PARAKEET_ID
        and data["model_sha256"] == _ASSETS
        and data["model_revision"] == _REVISION
        and data["sherpa_onnx_pin"] == data["sherpa_onnx_version"] == _RUNTIME,
        "unexpected offline question configuration",
    )
    fields(data["cohorts"], _COHORTS, "question cohorts")
    cohorts = {}
    outcomes = {"questions": [], "controls": []}
    pcm_hashes = set()
    for name, (rate, groups) in _COHORTS.items():
        cohort = data["cohorts"][name]
        whole = name != "noise44"
        hashes = (
            ("ordered_pcm_hashes_sha256", "fixtures_sha256")
            if whole
            else ("ordered_pcm_hashes_sha256",)
        )
        fields(cohort, ("sample_rate", *hashes, "groups"), "cohort")
        require(
            count(cohort["sample_rate"])
            and cohort["sample_rate"] == rate
            and all(is_sha256(cohort[key]) for key in hashes),
            "unexpected cohort rate or fixture fingerprint",
        )
        pcm_hash = cohort["ordered_pcm_hashes_sha256"]
        require(pcm_hash not in pcm_hashes, "duplicated cohort fingerprint")
        pcm_hashes.add(pcm_hash)
        fields(cohort["groups"], groups, "cohort groups")
        summaries = cohorts[name] = {}
        for group, trials in groups.items():
            control = group == "controls"
            row = _group(cohort["groups"][group], trials, control=control, whole=whole)
            outcomes["controls" if control else "questions"].append(row)
            summaries[group] = row
    totals = {
        name: {key: sum(row[key] for row in rows) for key in rows[0]}
        for name, rows in outcomes.items()
    }
    return {"aggregate_only": True, **totals, "cohorts": cohorts}


def paced(data):
    fields(
        data,
        (
            "platform",
            "hardware",
            "synthetic",
            "input_rate_hz",
            "question_verifier",
            "cross_check",
            "direct_questions",
            "question_model_id",
            "trials",
        ),
        "paced draft receipt",
    )
    require(
        data["question_model_id"] == PARAKEET_ID and count(data["input_rate_hz"]),
        "unexpected paced model or sample rate",
    )
    result = audit_paced(data, "Linux", general.RATE, direct=True)
    require(
        not (result["automatic_exact"] or result["automatic_wrong"]),
        "draft-only paced replay reports an automatic answer",
    )
    rows = data["trials"]
    require(
        len({row["pcm_sha256"] for row in rows}) == len(rows), "repeated paced clip"
    )
    for row in rows:
        optional = ("direct_exact",) if "direct_exact" in row else ()
        fields(row, (*_PACED_FIELDS, *optional), "paced draft trial")
        elapsed = row["yield_to_decision_ms"]
        direct = row.get("direct_exact")
        require(
            row["frames"] > 0
            and duration(row["max_simulated_callback_late_ms"])
            and (
                elapsed is None
                if row["followup"] == "no_followup"
                else count(elapsed) and elapsed <= 10000
            )
            and (direct is None or type(direct) is bool)
            and (
                row["followup"] != "suggested"
                or type(direct) is bool
                and (not direct or row["draft_exact"] is True)
            ),
            "inconsistent paced draft timing or score",
        )
    return {
        "trials": len(rows),
        "yielded": result["yielded"],
        "exact_drafts": result["drafts_exact"],
        "wrong_drafts": result["drafts"] - result["drafts_exact"],
        "abstentions": len(rows) - result["drafts"],
        "automatic_answers": result["automatic_exact"] + result["automatic_wrong"],
    }


def browser(data):
    submit = "spoken_draft_required_explicit_submit"
    fields(
        data,
        ("platform", "browser", "hardware", "direct_questions", submit, *ROOM_CHECKS),
        "browser draft receipt",
    )
    require(
        data["platform"] == "Linux"
        and data["browser"] == "Chromium"
        and data["hardware"] is False
        and data["direct_questions"] is True
        and data[submit] is True
        and all(data[key] is (key != "cross_check") for key in ROOM_CHECKS),
        "simulated browser draft or explicit submission check failed",
    )
    return {
        "runs": 1,
        submit: data[submit],
        "answer_after_submit": data["answer_from_pixels"],
    }


def audit(directory=EVIDENCE):
    reports, failures = {}, {}
    for name, validate in (
        ("questions", questions),
        ("paced", paced),
        ("browser", browser),
    ):
        path = Path(directory) / f"parakeet-{name}-linux.json"
        try:
            reports[name] = validate(read_json(path.read_text(encoding="utf-8-sig")))
        except FileNotFoundError:
            failures[name] = "missing"
        except (OSError, ValueError, RecursionError, OverflowError):
            failures[name] = "invalid"
    return {"ok": not failures, "reports": reports, "failures": failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=EVIDENCE, type=Path)
    result = audit(parser.parse_args().directory)
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
