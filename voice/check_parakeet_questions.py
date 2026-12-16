"""Measure unscored local Parakeet on the frozen direct-question capture pipeline."""

import argparse
import hashlib
import json
import re
from collections import Counter
from functools import partial
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from duplex.parakeet import _ASSETS, Parakeet
from voice import bench_questions as bench
from voice import check_generalization as independent
from voice.direct_question import DirectQuestion
from voice.question_verifier import PARAKEET_ID, _whisper_text


class UnscoredParakeet:
    """Adapt the capture rate to the 24 kHz Parakeet interface; preserve missing scores."""

    model_id = PARAKEET_ID

    def __init__(self, engine):
        self.engine = engine
        self.last = None

    def transcribe(self, pcm, rate):
        import numpy as np

        from voice.challenge import _pcm, _resample

        start = perf_counter()
        native_pcm = _pcm(
            _resample(np.frombuffer(pcm, dtype="<i2"), rate, 24000)
        ).tobytes()
        text = _whisper_text(self.engine.transcribe(native_pcm))
        self.last = {
            "words": text,
            "capture_sha256": hashlib.sha256(pcm).hexdigest(),
            "input_sha256": hashlib.sha256(native_pcm).hexdigest(),
            "decode_ms": round(1000 * (perf_counter() - start), 2),
        }
        return text, None


def evaluate_row(engine, trial, pcm, rate, *, whole):
    expected = trial.phrase if trial.category == "question" else None
    onset, pre, blocks = bench.captured_blocks(pcm, rate)
    engine.last = None
    response = bench.decode(
        partial(DirectQuestion, verifier=engine),
        None,
        rate,
        onset,
        pre,
        blocks,
        expected,
    )
    endpoint = engine.last
    row = {
        **vars(trial),
        "expected": expected,
        "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
        "onset_audio_ms": onset * bench.FRAME_MS if onset is not None else None,
        "endpoint": endpoint,
        "result": independent.score(response, expected),
    }
    if whole:
        engine.transcribe(pcm, rate)
        row["whole_clip"] = engine.last
    return row


def summarize(rows):
    groups = {
        "questions": [row for row in rows if row["expected"] is not None],
        "controls": [row for row in rows if row["expected"] is None],
    }
    if any(row["suite"] == "original" for row in rows):
        for suite in ("original", "holdout"):
            groups[suite + "_questions"] = [
                r for r in groups["questions"] if r["suite"] == suite
            ]
    output = {}
    for name, group in groups.items():
        if not group:
            continue
        outcomes = independent.summarize_group(group)
        for key in ("endpoint", "whole_clip"):
            if key in group[0]:
                outcomes[key] = dict(
                    Counter(
                        "not_decoded"
                        if row[key] is None
                        else "exact"
                        if row[key]["words"] == row["phrase"]
                        else "different"
                        for row in group
                    )
                )
        output[name] = outcomes
    return output


def summary_report(report):
    """Project a detailed synthetic run onto fixed outcome categories and hashes."""
    if (
        report.get("synthetic") is not True
        or report.get("paced") is not False
        or report.get("engine") != PARAKEET_ID
        or report.get("model_sha256") != _ASSETS
        or report["score"] is not None
    ):
        raise ValueError("Expected a generated unscored run with the pinned model.")

    rates = {"frozen16": 16000, "generalization44": 44100, "noise44": 44100}
    if set(report["cohorts"]) != rates.keys():
        raise ValueError("Expected all three question cohorts.")
    output = {}
    for name, rate in rates.items():
        cohort = report["cohorts"][name]
        if cohort["sample_rate"] != rate:
            raise ValueError("Unexpected cohort sample rate.")
        rows = cohort["trials"]
        digest = hashlib.sha256()
        for row in rows:
            if not re.fullmatch(r"[0-9a-f]{64}", row["pcm_sha256"]):
                raise ValueError("Invalid generated input hash.")
            digest.update(bytes.fromhex(row["pcm_sha256"]))
        groups = summarize(rows)
        if name == "frozen16":
            # Original and additional questions are disjoint. Controls are separate.
            del groups["questions"]
        counts = {}
        for group, outcomes in groups.items():
            categories = {}
            for field, keys in (
                ("automatic", ("exact", "accepted_wrong", "false_accept", "rejected")),
                ("manual_review", ("exact", "wrong", "offered", "none")),
                ("endpoint", ("exact", "different", "not_decoded")),
                ("whole_clip", ("exact", "different", "not_decoded")),
            ):
                if field not in outcomes:
                    continue
                values = outcomes[field]
                if set(values).difference(keys):
                    raise ValueError("Unrecognized outcome category.")
                categories[field] = {key: values.get(key, 0) for key in keys}
            counts[group] = {
                "trials": outcomes["trials"],
                "onsets": outcomes["onsets"],
                **categories,
            }
        output[name] = {
            "sample_rate": rate,
            # Hash the ordered 32-byte digests, including the nine noise mixtures.
            "ordered_pcm_hashes_sha256": digest.hexdigest(),
            "groups": counts,
        }
        if "fixtures_sha256" in cohort:
            if not re.fullmatch(r"[0-9a-f]{64}", cohort["fixtures_sha256"]):
                raise ValueError("Invalid generated fixture hash.")
            output[name]["fixtures_sha256"] = cohort["fixtures_sha256"]

    result = {
        "format_version": 1,
        "synthetic": True,
        "paced": False,
        "score": None,
        "engine": PARAKEET_ID,
        "model_sha256": dict(_ASSETS),
        "model_revision": "84b478d541cdbf0c296a7ab5f1e20a6f8f998114",
        "sherpa_onnx_pin": "2.0.4",
        "cohorts": output,
    }
    if "sherpa_onnx_version" in report:
        runtime = report["sherpa_onnx_version"]
        if not re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,3}", runtime):
            raise ValueError("Invalid recorded runtime version.")
        result["sherpa_onnx_version"] = runtime
    return result


def run(path, archive):
    from voice import check_question_noise as noise
    from voice.check_capture_load import trial_audio

    engine = UnscoredParakeet(Parakeet(path))
    trials = bench.corpus("all")
    clips, rate = bench.read_fixtures(archive, trials, 16000)
    cohorts = {}
    for name, items, sr in (
        ("frozen16", ((t, clips[t.id]) for t in trials), rate),
        (
            "generalization44",
            ((t, bench.fixture(t, independent.RATE)) for t in independent.corpus()),
            independent.RATE,
        ),
    ):
        digest = hashlib.sha256()
        rows = []
        for trial, pcm in items:
            digest.update(trial.id.encode("ascii"))
            digest.update(len(pcm).to_bytes(8, "little"))
            digest.update(pcm)
            rows.append(evaluate_row(engine, trial, pcm, sr, whole=True))
        cohorts[name] = {
            "sample_rate": sr,
            "fixtures_sha256": digest.hexdigest(),
            "trials": rows,
            "summary": summarize(rows),
        }
    rows = []
    clips = trial_audio(archive, noise.RATE)
    for level in (-55, -50, -45):
        for index, (phrase, pcm) in enumerate(clips):
            trial = bench.Trial(
                f"noise-{abs(level)}-{index + 1}", "noise", "question", "slt", phrase
            )
            rows.append(
                {
                    **evaluate_row(
                        engine,
                        trial,
                        noise.mix(pcm, level, 471 + index),
                        noise.RATE,
                        whole=False,
                    ),
                    "noise_dbfs": level,
                    "trial": index + 1,
                }
            )
    cohorts["noise44"] = {
        "sample_rate": noise.RATE,
        "trials": rows,
        "summary": summarize(rows),
    }
    return {
        "synthetic": True,
        "paced": False,
        "engine": engine.model_id,
        "sherpa_onnx_version": version("sherpa-onnx"),
        "model_sha256": dict(_ASSETS),
        "score": None,
        "cohorts": cohorts,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument(
        "--from-report",
        type=Path,
        help="Read a saved detailed run without loading the model.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--summary",
        action="store_true",
        help="Print aggregate counts and input fingerprints (default).",
    )
    mode.add_argument(
        "--detailed",
        action="store_true",
        help="Include individual generated phrases and decoder readings.",
    )
    args = parser.parse_args(argv)
    if args.from_report:
        if args.model or args.fixtures or args.detailed:
            parser.error(
                "--from-report takes only a detailed report and produces a summary"
            )
        report = json.loads(args.from_report.read_text(encoding="utf-8"))
    else:
        if not args.model or not args.fixtures:
            parser.error("provide --model and --fixtures, or --from-report")
        report = run(args.model, args.fixtures)
    print(json.dumps(report if args.detailed else summary_report(report), indent=2))


if __name__ == "__main__":
    main()
