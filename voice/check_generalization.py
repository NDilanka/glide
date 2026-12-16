"""Replay 24 independent synthetic follow-ups at the 44.1 kHz laptop rate."""

import argparse
import hashlib
import json
import platform
from collections import Counter
from functools import partial
from pathlib import Path
from statistics import median

from .bench_questions import (
    FRAME_MS,
    PREROLL_MS,
    SPEAKERS,
    Trial,
    captured_blocks,
    decode,
    fixture,
    load_baseline,
)
from .question_mode import add_question_mode, check_question_mode

RATE = 44100
QUESTIONS = (
    "which printer is selected",
    "did the payment go through",
    "what does the label under the icon say",
    "is the microphone muted",
    "how long is the video",
    "which checkbox is empty",
    "can you tell me the renewal price",
    "who is listed as the owner",
    "where is the cursor",
    "when does the offer expire",
    "are both pages the same size",
    "why does this field have an asterisk",
)
CONTROLS = (
    ("command", "turn down the volume"),
    ("background", "the printer is next to the window"),
    ("background", "i can ask about the price tomorrow"),
    ("command", "could you mute the microphone"),
    ("background", "i wonder whether the offer expires soon"),
    ("command", "please move the image to the left"),
    ("command", "what is the total and then submit the form"),
    ("background", "she wanted to know who owned the account"),
    ("command", "set a reminder for tomorrow"),
    ("command", "would you turn off the subtitles"),
    ("background", "the cursor disappeared again"),
    ("background", "we usually watch the short version"),
)


def corpus():
    return [
        Trial(
            f"{prefix}-{index + 1:02}",
            "generalization",
            category,
            SPEAKERS[index % len(SPEAKERS)],
            phrase,
        )
        for prefix, entries in (
            ("question", [("question", phrase) for phrase in QUESTIONS]),
            ("control", CONTROLS),
        )
        for index, (category, phrase) in enumerate(entries)
    ]


def sha256_file(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def model_digest(path):
    if path.is_file():
        return sha256_file(path)
    files = {
        file.relative_to(path).as_posix(): sha256_file(file)
        for file in sorted(path.rglob("*"))
        if file.is_file()
    }
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def score(result, expected):
    automatic = {"mismatch": "accepted_wrong", "no_onset": "rejected"}.get(
        result["status"], result["status"]
    )
    suggestion = result.get("suggestion")
    if not suggestion:
        review = "none"
    elif expected is None:
        review = "offered"
    else:
        review = "exact" if suggestion == expected else "wrong"
    return {**result, "automatic": automatic, "manual_review": review}


def summarize(rows):
    questions = [row for row in rows if row["category"] == "question"]
    commands = [row for row in rows if row["category"] == "command"]
    background = [row for row in rows if row["category"] == "background"]
    return {
        name: summarize_group(group)
        for name, group in (
            ("questions", questions),
            ("controls", commands + background),
            ("command_controls", commands),
            ("background_controls", background),
        )
    }


def summarize_group(rows):
    results = [row["result"] for row in rows]
    exact = [result for result in results if result["automatic"] == "exact"]
    timings = {}
    for label, field, selection, statistic in (
        ("median_decision_from_onset_ms", "decision_from_onset_ms", results, median),
        ("median_exact_from_onset_ms", "decision_from_onset_ms", exact, median),
        ("median_decoder_processing_ms", "decoder_processing_ms", results, median),
        ("max_decoder_call_ms", "max_decoder_call_ms", results, max),
    ):
        values = [
            result[field] for result in selection if result.get(field) is not None
        ]
        timings[label] = statistic(values) if values else None
    return {
        "trials": len(rows),
        "onsets": sum(row["onset_audio_ms"] is not None for row in rows),
        "automatic": dict(
            sorted(Counter(result["automatic"] for result in results).items())
        ),
        "manual_review": dict(
            sorted(Counter(result["manual_review"] for result in results).items())
        ),
        **timings,
    }


def benchmark(
    model,
    baseline=None,
    question_model=None,
    *,
    cross_check=False,
    direct_questions=False,
):
    from vosk import Model, SetLogLevel

    if cross_check and (baseline is not None or question_model is None):
        raise ValueError(
            "--cross-check requires --question-model and the current decoder"
        )
    SetLogLevel(-1)
    if direct_questions and (
        cross_check or baseline is not None or question_model is None
    ):
        raise ValueError(
            "Direct question mode requires a local verifier and no baseline or cross-check"
        )
    engine = None if direct_questions else Model(str(model))
    if direct_questions:
        from .direct_question import DirectQuestion

        decoder = DirectQuestion
        source = Path(__file__).with_name("direct_question.py")
    elif baseline is None:
        from .followup import Followup

        decoder = Followup
        source = Path(__file__).with_name("followup.py")
    else:
        decoder = load_baseline(baseline)
        source = baseline
    if question_model is not None:
        from .question_verifier import QuestionVerifier, direct_question_verifier

        load = direct_question_verifier if direct_questions else QuestionVerifier
        decoder = partial(decoder, verifier=load(question_model))
    if cross_check:
        decoder = partial(decoder, strict_review=True)

    decoder_sha256 = sha256_file(source)
    rows = []
    digest = hashlib.sha256()
    for trial in corpus():
        pcm = fixture(trial, RATE)
        digest.update(trial.id.encode("ascii"))
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)
        expected = trial.phrase if trial.category == "question" else None
        onset, preroll, following = captured_blocks(pcm, RATE)
        result = decode(decoder, engine, RATE, onset, preroll, following, expected)
        rows.append(
            {
                **vars(trial),
                "expected": expected,
                "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
                "onset_audio_ms": onset * FRAME_MS if onset is not None else None,
                "result": score(result, expected),
            }
        )

    return {
        "platform": platform.system(),
        "synthetic": True,
        "candidate": "baseline" if baseline is not None else "current",
        "cross_check": cross_check,
        "direct_questions": direct_questions,
        "decoder_sha256": decoder_sha256,
        "model": model.name,
        "model_sha256": model_digest(model),
        "verifier": question_model.name if question_model else None,
        "verifier_sha256": model_digest(question_model) if question_model else None,
        "fixtures_sha256": digest.hexdigest(),
        "sample_rate": RATE,
        "frame_ms": FRAME_MS,
        "preroll_ms": PREROLL_MS,
        "summary": summarize(rows),
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", type=Path, required=True, help="extracted Vosk model"
    )
    parser.add_argument("--question-model", type=Path, help="optional verifier model")
    parser.add_argument("--baseline", type=Path, help="trusted followup.py snapshot")
    add_question_mode(parser)
    parser.add_argument("--output", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args()
    check_question_mode(parser, args)
    if (args.cross_check or args.direct_questions) and args.baseline is not None:
        parser.error("Select the current decoder when using a question mode")

    report = json.dumps(
        benchmark(
            args.model,
            args.baseline,
            args.question_model,
            cross_check=args.cross_check,
            direct_questions=args.direct_questions,
        ),
        indent=2,
    )
    if args.output is None:
        print(report)
    else:
        args.output.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
