"""Audit saved direct-question replays against the frozen per-platform corpus."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval import audit_generalization as general
from eval.audit_development import matching, parse, require
from eval.audit_transcription import (
    EVIDENCE,
    PLATFORMS,
    audit_paced,
    audit_result,
)
from eval.audit_transcription import audit_report as audit_paired_report
from voice.check_generalization import score, summarize_group
from voice.question_verifier import _WHISPER_SHA256, _WHISPER_SMALL_SHA256

INITIAL_DECODER_SHA256 = (
    "5d37ae1ecde4185a2b60af013a48177258c9f14a1ca283bc041dc7ad4341f348"
)
# Both platforms' stored Whisper results used 70ed618, before the draft-only
# verifier option changed DirectQuestion. Keep those results attributable.
WHISPER_DECODER_70ED618 = (
    "1f42fab28298cb0e71039cd3393e99ead697adb01a63fbb4b877ae6cd1488762"
)
REPLAY_FIELDS = ("sample_rate", "frame_ms", "preroll_ms", "fixtures_sha256")
SCORE_FIELDS = {"automatic", "manual_review"}


def current_decoder_hashes():
    # Accept either newline convention for identical checked-out source.
    source = (ROOT / "voice/direct_question.py").read_bytes().replace(b"\r\n", b"\n")
    return {
        hashlib.sha256(contents).hexdigest()
        for contents in (source, source.replace(b"\n", b"\r\n"))
    }


def replay_decoder_hashes():
    return current_decoder_hashes() | {WHISPER_DECODER_70ED618}


def decoder_version(data):
    if not isinstance(data, dict) or "decoder_sha256" not in data:
        return {}
    digest = data["decoder_sha256"]
    version = (
        "initial"
        if digest == INITIAL_DECODER_SHA256
        else "70ed618"
        if digest == WHISPER_DECODER_70ED618
        else "checkout"
    )
    return {"decoder_source": version, "decoder_sha256": digest}


def audit_trial(row, paired):
    label = paired["id"]
    metadata = {
        key: paired[key]
        for key in ("id", "suite", "category", "speaker", "phrase", "expected")
    }
    require(
        isinstance(row, dict)
        and all(key in row and row[key] == value for key, value in metadata.items()),
        f"{label}: metadata disagrees with corpus",
    )
    for key in ("pcm_sha256", "onset_audio_ms"):
        require(
            key in row
            and type(row[key]) is type(paired[key])
            and row[key] == paired[key],
            f"{label}: {key} differs from paired replay",
        )

    result = row.get("result")
    require(isinstance(result, dict), f"{label}: missing decoder result")
    expected = metadata["expected"]
    measured = audit_result(
        {key: value for key, value in result.items() if key not in SCORE_FIELDS},
        row["onset_audio_ms"],
        expected,
        label,
        allow_suggestion=True,
    )
    decision = measured.get("decision_from_onset_ms")
    require(decision is None or decision <= 8000, f"{label}: invalid decision timing")
    if "suggestion" in measured:
        require(
            measured["suggestion"] is not None and decision is not None,
            f"{label}: draft requires text and a decision time",
        )
    derived = score(measured, expected)
    require(derived == result, f"{label}: scores disagree with reported text")
    return {**row, "result": derived}


def audit_report(data, paired, decoder_hashes):
    require(isinstance(data, dict), "invalid report envelope")
    require(
        data.get("platform") == paired["platform"]
        and data.get("synthetic") is True
        and data.get("decoder") == "DirectQuestion",
        "unexpected platform, source or decoder",
    )
    require(
        isinstance(data.get("decoder_sha256"), str)
        and data["decoder_sha256"] in decoder_hashes,
        "decoder SHA-256 disagrees with source",
    )
    require(
        isinstance(data.get("verifier"), str)
        and data["verifier"].strip()
        and data.get("verifier_sha256") == _WHISPER_SHA256,
        "unexpected Whisper verifier identity",
    )
    for field in REPLAY_FIELDS:
        require(
            type(data.get(field)) is type(paired[field])
            and data[field] == paired[field],
            f"{field} differs from paired replay",
        )
    rows = data.get("trials")
    require(
        isinstance(rows, list) and len(rows) == len(paired["trials"]),
        "wrong trial count",
    )
    rows = [
        audit_trial(row, reference)
        for row, reference in zip(rows, paired["trials"], strict=True)
    ]
    questions = [row for row in rows if row["category"] == "question"]
    controls = [row for row in rows if row["category"] != "question"]
    summary = {
        "questions": summarize_group(questions),
        "original_questions": summarize_group(
            [row for row in questions if row["suite"] == "original"]
        ),
        "holdout_questions": summarize_group(
            [row for row in questions if row["suite"] == "holdout"]
        ),
        "controls": summarize_group(controls),
    }
    require(
        matching(summary, data.get("summary")), "summary disagrees with trial results"
    )
    return {
        "platform": data["platform"],
        "decoder_sha256": data["decoder_sha256"],
        "verifier": data["verifier"],
        "verifier_sha256": data["verifier_sha256"],
        **{field: data[field] for field in REPLAY_FIELDS},
        "summary": summary,
    }


def audit_noise(data, platform, *, prior=False):
    hashes = (
        {"dfe24e528c7a1dd276fd2b95976c49bd1f32f59c931474efe8f17ae20aac8363"}
        if prior
        else replay_decoder_hashes()
    )
    rows = data.get("trials") if isinstance(data, dict) else None
    require(
        isinstance(rows, list)
        and len(rows) == 9
        and data.get("platform") == platform
        and data.get("synthetic") is True
        and data.get("hardware") is False
        and data.get("input_rate_hz") == 44100
        and data.get("peak_speech_dbfs") == -29
        and general.is_sha256(data.get("decoder_sha256"))
        and data["decoder_sha256"] in hashes,
        "invalid noise test configuration",
    )
    for index, row in enumerate(rows):
        require(isinstance(row, dict), "expected a noise trial")
        automatic, draft = row["automatic_exact"], row["draft_exact"]
        require(
            row["noise_dbfs"] == (-55, -50, -45)[index // 3]
            and row["trial"] == index % 3 + 1
            and general.is_sha256(row["pcm_sha256"])
            and type(row["decoded"]) is bool
            and type(row["onset"]) is bool
            and (not row["decoded"] or row["onset"])
            and (
                general.is_frame_time(row["decision_audio_ms"])
                if row["onset"]
                else row["decision_audio_ms"] is None
            )
            and all(
                value is None or type(value) is bool for value in (automatic, draft)
            )
            and sum(value is not None for value in (automatic, draft))
            <= int(row["decoded"]),
            f"invalid noise trial {index + 1}",
        )
    return {
        "decoded": sum(row["decoded"] for row in rows),
        "automatic_exact": sum(row["automatic_exact"] is True for row in rows),
        "automatic_wrong": sum(row["automatic_exact"] is False for row in rows),
        "exact_drafts": sum(row["draft_exact"] is True for row in rows),
        "wrong_drafts": sum(row["draft_exact"] is False for row in rows),
    }


def audit_extra(root, platform, kind, data):
    """Check the separate 44.1 kHz cohort and live application simulations."""
    require(isinstance(data, list if kind == "room-direct" else dict), "invalid report")
    if kind in ("paced-small", "paced-small-before", "paced-small-short"):
        reference = parse(
            (
                root / general.EVIDENCE / f"paced-direct-{platform.lower()}.json"
            ).read_text(encoding="utf-8")
        )
        audit_paced(reference, platform, 44100, direct=True)
        result = audit_paced(data, platform, 44100, direct=True)
        timings = {}
        for model, report in (("small.en", data), ("base.en", reference)):
            require(
                report.get("question_model_id") == model, "wrong model for paced check"
            )
            times = []
            for trial, baseline in zip(
                report["trials"], reference["trials"], strict=True
            ):
                require(
                    trial["pcm_sha256"] == baseline["pcm_sha256"],
                    "different paced inputs",
                )
                elapsed = trial["yield_to_decision_ms"]
                require(
                    elapsed is None
                    if trial["followup"] == "no_followup"
                    else type(elapsed) is int and 0 <= elapsed <= 10000,
                    "unexpected paced delay",
                )
                times.append(elapsed)
            timings[model] = times
        return {**result, "yield_to_decision_ms": timings}
    if kind == "noise-small":
        reference = parse(
            (
                root / general.EVIDENCE / f"noise-direct-{platform.lower()}.json"
            ).read_text(encoding="utf-8")
        )
        audit_noise(reference, platform)
        result = audit_noise(data, platform)
        require(
            data.get("question_model_id") == "small.en"
            and all(
                a["pcm_sha256"] == b["pcm_sha256"]
                for a, b in zip(reference["trials"], data["trials"], strict=True)
            ),
            "unexpected model or noise comparison clips",
        )
        return result
    if kind == "noise-direct":
        result = audit_noise(data, platform)
        if platform == "Linux":
            prior = parse(
                (root / general.EVIDENCE / "noise-prior-linux.json").read_text(
                    encoding="utf-8"
                )
            )
            result["before"] = audit_noise(prior, platform, prior=True)
            require(
                all(
                    a["pcm_sha256"] == b["pcm_sha256"]
                    for a, b in zip(prior["trials"], data["trials"], strict=True)
                ),
                "noise reference clips differ",
            )
        return result
    if kind == "room-direct":
        return general.audit_room(
            data, platform, "Edge" if platform == "Windows" else "Chromium", direct=True
        )
    require(data.get("platform") == platform, "wrong platform")
    if kind == "gguf-direct":
        require(data.get("hardware") is False, "expected simulated devices")
        return general.audit_gguf(data, direct=True)
    candidate = general.audit_report(data, "current")
    require(
        candidate.get("direct_questions") is True
        and not candidate["cross_check"]
        and candidate["decoder_sha256"] in replay_decoder_hashes()
        and candidate["verifier_sha256"]
        == (
            _WHISPER_SMALL_SHA256
            if kind in ("small", "small-short")
            else _WHISPER_SHA256
        ),
        "unexpected decoder",
    )
    if kind in ("small", "small-short"):
        base, _ = general.read_report(
            root / general.EVIDENCE / f"direct-{platform.lower()}.json", "current"
        )
        require(
            base["verifier_sha256"] == _WHISPER_SHA256
            and base.get("direct_questions") is True
            and base["fixtures_sha256"] == candidate["fixtures_sha256"]
            and all(
                a["pcm_sha256"] == b["pcm_sha256"]
                and a["onset_audio_ms"] == b["onset_audio_ms"]
                for a, b in zip(base["trials"], candidate["trials"], strict=True)
            ),
            "different inputs in model comparison",
        )
        return {"summary": candidate["summary"], "base_summary": base["summary"]}
    prior, _ = general.read_report(
        root / general.EVIDENCE / f"strict-{platform.lower()}.json", "current"
    )
    require(prior["cross_check"], "expected cross-check reference")
    return {
        "summary": candidate["summary"],
        "comparison": general.compare_runs(prior, candidate),
    }


def audit(root=ROOT):
    reports, failures = {}, {}
    decoder_hashes = replay_decoder_hashes()
    for platform in PLATFORMS:
        suffix = platform.lower()
        paired_path = EVIDENCE / f"paired-{suffix}.json"
        try:
            paired = parse((root / paired_path).read_text(encoding="utf-8-sig"))
            audit_paired_report(paired, platform)
        except (OSError, ValueError, KeyError, OverflowError) as error:
            failures[paired_path.as_posix()] = str(error)
            continue

        for kind, hashes in (
            ("direct", decoder_hashes),
            ("direct-initial", {INITIAL_DECODER_SHA256}),
        ):
            path = EVIDENCE / f"{kind}-{suffix}.json"
            name = path.as_posix()
            try:
                raw = (root / path).read_bytes()
                data = parse(raw.decode("utf-8-sig"))
                summary = audit_report(data, paired, hashes)
                reports[name] = {
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    **decoder_version(data),
                    **summary,
                }
            except FileNotFoundError:
                if kind == "direct":
                    failures[name] = "evidence file is missing"
            except (OSError, ValueError, KeyError, OverflowError) as error:
                failures[name] = str(error)
        kinds = [
            "direct",
            "room-direct",
            "gguf-direct",
            "noise-direct",
            "small",
            "paced-small",
            "noise-small",
        ]
        if platform == "Linux":
            kinds.extend(["paced-small-before", "small-short", "paced-small-short"])
        for kind in kinds:
            path = general.EVIDENCE / f"{kind}-{suffix}.json"
            if root != ROOT and not (root / path).exists():
                continue
            try:
                raw = (root / path).read_bytes()
                data = parse(raw.decode("utf-8-sig"))
                summary = audit_extra(root, platform, kind, data)
                reports[path.as_posix()] = {
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    **decoder_version(data),
                    **summary,
                }
            except (OSError, ValueError, KeyError, OverflowError) as error:
                failures[path.as_posix()] = str(error)
    return {"ok": not failures, "reports": reports, "failures": failures}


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
