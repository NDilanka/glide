"""Replay synthetic questions and controls through the local follow-up decoder.

Generate with FFmpeg/Flite, or replay a fixture ZIP on Windows without FFmpeg.
Compare against a trusted snapshot of voice/followup.py with --baseline.
"""

import argparse
import hashlib
import importlib.util
import itertools
import json
import math
import platform
import struct
import time
from collections import Counter, deque
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from statistics import median
from zipfile import ZIP_LZMA, ZipFile, ZipInfo

from .activity import SpeechActivity
from .followup import Followup

FRAME_MS = 50
PREROLL_MS = 500
SPEAKERS = ("slt", "awb", "rms", "kal")
ORIGINAL = (
    "what is on the screen",
    "where is the menu",
    "can you read the text",
    "what is the time",
)
QUESTIONS = (
    "which tab has the budget spreadsheet",
    "how many unread messages are there",
    "why is the export button grayed out",
    "is there a download in progress",
    "where did the notification come from",
    "what account am i signed into",
    "can you see a warning near the clock",
    "does this page show the invoice date",
    "who sent the last message in this thread",
    "when was this document last edited",
    "what does the red badge mean",
    "are any calendar events overlapping",
    "how much space is left on this drive",
    "which row has the highest total",
    "where can i find the page number",
    "what is written below the chart",
    "can you read the address in the blue box",
    "do you see a link to the full report",
    "was the update successful",
    "were there any warnings in the log",
    "could you tell me which folder is open",
    "did the save dialog close",
    "can you tell whether captions are enabled",
    "has the file finished uploading",
)
CONTROLS = (
    ("stop", "glide stop"),
    ("stop", "glide cancel"),
    ("stop", "stop"),
    ("stop", "red panda"),
    ("command", "glide approve the plan"),
    ("command", "please delete the selected draft"),
    ("command", "can you open the settings"),
    ("command", "could you archive the old report"),
    ("command", "would you send that file to everyone"),
    ("command", "what is above the chart and please send the invoice"),
    ("command", "where is the help button then click it"),
    ("command", "when you are done please open the menu"),
    ("chatter", "i will check the calendar after lunch"),
    ("chatter", "the download appears to be finished"),
    ("chatter", "she asked which folder was open"),
    ("chatter", "we can read the new draft tomorrow"),
    ("chatter", "that tab has been open all morning"),
    ("chatter", "there might be a warning near the clock"),
    ("silence", ""),
    ("steady_tone", ""),
)


@dataclass(frozen=True)
class Trial:
    id: str
    suite: str
    category: str
    speaker: str | None
    phrase: str


def corpus(suite):
    trials = []
    if suite in {"all", "original"}:
        for index, (phrase, speaker) in enumerate(
            itertools.product(ORIGINAL, SPEAKERS)
        ):
            trials.append(
                Trial(
                    f"original-{index + 1:02}", "original", "question", speaker, phrase
                )
            )
    if suite in {"all", "holdout"}:
        for index, phrase in enumerate(QUESTIONS):
            speaker = SPEAKERS[index % len(SPEAKERS)]
            trials.append(
                Trial(
                    f"question-{index + 1:02}", "holdout", "question", speaker, phrase
                )
            )
        for index, (category, phrase) in enumerate(CONTROLS):
            speaker = SPEAKERS[index % len(SPEAKERS)] if phrase else None
            trials.append(
                Trial(f"control-{index + 1:02}", "holdout", category, speaker, phrase)
            )
    return trials


def fixture(trial, rate):
    if trial.speaker:
        from .test_followup import synthesize_question

        return synthesize_question(rate, trial.phrase, trial.speaker)
    if trial.category == "steady_tone":
        # A stable fan-like harmonic sound should not count as changing speech.
        samples = (
            round(2400 * math.sin(2 * math.pi * 200 * i / rate)) for i in range(rate)
        )
        return (
            bytes(rate // 2)
            + b"".join(struct.pack("<h", x) for x in samples)
            + bytes(rate)
        )
    return bytes(rate * 4)


def write_fixtures(path, trials, clips, rate):
    manifest = json.dumps(
        {
            "format": 1,
            "rate": rate,
            "trials": {trial.id: vars(trial) for trial in trials},
        }
    )
    with ZipFile(path, "w") as archive:
        archive.writestr(ZipInfo("manifest.json"), manifest)
        for trial_id, pcm in clips.items():
            archive.writestr(ZipInfo(f"{trial_id}.pcm"), pcm, compress_type=ZIP_LZMA)


def read_fixtures(path, trials, rate):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        fixture_rate = manifest["rate"]
        if manifest["format"] != 1 or fixture_rate not in (16000, 44100, 48000):
            raise ValueError("Unsupported fixture format or sample rate.")
        if rate is not None and rate != fixture_rate:
            raise ValueError(
                "The requested sample rate differs from the fixture archive."
            )
        clips = {}
        for trial in trials:
            if manifest["trials"].get(trial.id) != vars(trial):
                raise ValueError(f"Fixture metadata does not match {trial.id}.")
            member = archive.getinfo(f"{trial.id}.pcm")
            if not 0 < member.file_size <= 20 * fixture_rate or member.file_size % 2:
                raise ValueError(f"Invalid PCM size for {trial.id}.")
            clips[trial.id] = archive.read(member)
    return clips, fixture_rate


def load_baseline(path):
    # This option accepts only a trusted local source snapshot supplied by the caller.
    spec = importlib.util.spec_from_file_location("voice._bench_baseline", path)
    if spec is None or spec.loader is None:
        raise ValueError("The baseline must be a local Python source file.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Followup


def captured_blocks(pcm, rate):
    detector = SpeechActivity()
    preroll = deque(maxlen=PREROLL_MS // FRAME_MS)
    block_size = rate * FRAME_MS // 1000 * 2
    # Give a decoder that finds no endpoint time to reach its production limit.
    padded = pcm + bytes(rate * 2 * 8)
    for offset in range(0, len(pcm) - block_size + 1, block_size):
        block = padded[offset : offset + block_size]
        preroll.append(block)
        if detector.feed(block, rate, raw=block):
            after = range(offset + block_size, len(padded) - block_size + 1, block_size)
            return (
                offset // block_size + 1,
                tuple(preroll),
                (padded[i : i + block_size] for i in after),
            )
    return None, (), ()


def decode(decoder, engine, rate, onset, preroll, following, expected):
    if onset is None:
        return {"status": "no_onset", "transcript": None}

    start = time.perf_counter_ns()
    capture = decoder(engine, rate)
    processing_ns = time.perf_counter_ns() - start
    max_block_ns = processing_ns
    answer = None
    decision_from_onset_ms = None
    for index, block in enumerate(itertools.chain(preroll, following)):
        start = time.perf_counter_ns()
        answer = capture.feed(block)
        elapsed = time.perf_counter_ns() - start
        processing_ns += elapsed
        max_block_ns = max(max_block_ns, elapsed)
        if answer is not None or capture.expired:
            decision_from_onset_ms = max(0, index + 1 - len(preroll)) * FRAME_MS
            break
    status = "rejected"
    if answer is not None:
        status = (
            "false_accept"
            if expected is None
            else "exact"
            if answer == expected
            else "mismatch"
        )
    return {
        "status": status,
        "transcript": answer,
        **(
            {"suggestion": capture.suggestion}
            if getattr(capture, "suggestion", None)
            else {}
        ),
        "decision_from_onset_ms": decision_from_onset_ms,
        "decoder_processing_ms": round(processing_ns / 1_000_000, 2),
        "max_decoder_call_ms": round(max_block_ns / 1_000_000, 2),
    }


def summarize(rows, names):
    groups = {
        "original_questions": [row for row in rows if row["suite"] == "original"],
        "holdout_questions": [
            row
            for row in rows
            if row["suite"] == "holdout" and row["category"] == "question"
        ],
        "holdout_controls": [row for row in rows if row["category"] != "question"],
    }
    report = {}
    for group, group_rows in groups.items():
        if not group_rows:
            continue
        report[group] = {
            "trials": len(group_rows),
            "onsets": sum(row["onset_audio_ms"] is not None for row in group_rows),
        }
        for name in names:
            results = [row[name] for row in group_rows]
            decided = [
                result["decision_from_onset_ms"]
                for result in results
                if result.get("decision_from_onset_ms") is not None
            ]
            exact = [
                result["decision_from_onset_ms"]
                for result in results
                if result["status"] == "exact"
            ]
            processing = [
                result["decoder_processing_ms"]
                for result in results
                if "decoder_processing_ms" in result
            ]
            report[group][name] = {
                "outcomes": dict(
                    sorted(Counter(result["status"] for result in results).items())
                ),
                "median_decision_from_onset_ms": median(decided) if decided else None,
                "median_exact_from_onset_ms": median(exact) if exact else None,
                "median_decoder_processing_ms": median(processing)
                if processing
                else None,
                "max_decoder_call_ms": max(
                    (result.get("max_decoder_call_ms", 0) for result in results),
                    default=0,
                ),
            }
    return report


def benchmark(
    model, baseline, rate, trials, clips, question_model=None, *, cross_check=False
):
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    engine = Model(str(model))
    if cross_check and not question_model:
        raise ValueError("Cross-check requires a second model")
    decoders = {"current": Followup}
    if question_model:
        from .question_verifier import QuestionVerifier

        decoders["current"] = partial(
            Followup,
            verifier=QuestionVerifier(question_model),
            strict_review=cross_check,
        )
    if baseline:
        decoders["baseline"] = load_baseline(baseline)

    rows = []
    digest = hashlib.sha256()
    for trial in trials:
        pcm = clips[trial.id]
        digest.update(trial.id.encode("ascii"))
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)
        onset, preroll, following = captured_blocks(pcm, rate)
        following = tuple(following)
        expected = trial.phrase if trial.category == "question" else None
        row = {
            **vars(trial),
            "expected": expected,
            "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
            "onset_audio_ms": onset * FRAME_MS if onset is not None else None,
        }
        # Alternate decoder order to reduce systematic warm-cache bias.
        order = list(decoders if len(rows) % 2 == 0 else reversed(decoders))
        for name in order:
            row[name] = decode(
                decoders[name], engine, rate, onset, preroll, following, expected
            )
        rows.append(row)
    return {
        "platform": platform.system(),
        "synthetic": True,
        "cross_check": cross_check,
        "verifier": question_model.name if question_model else None,
        "model": model.name,
        "baseline_sha256": hashlib.sha256(baseline.read_bytes()).hexdigest()
        if baseline
        else None,
        "fixtures_sha256": digest.hexdigest(),
        "sample_rate": rate,
        "frame_ms": FRAME_MS,
        "preroll_ms": PREROLL_MS,
        "summary": summarize(rows, decoders),
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question-model", type=Path)
    parser.add_argument("--cross-check", action="store_true")
    parser.add_argument("--model", type=Path, help="extracted Vosk model directory")
    parser.add_argument(
        "--baseline", type=Path, help="trusted previous followup.py snapshot"
    )
    parser.add_argument(
        "--suite", choices=("all", "original", "holdout"), default="all"
    )
    parser.add_argument("--rate", type=int, choices=(16000, 44100, 48000))
    fixtures = parser.add_mutually_exclusive_group()
    fixtures.add_argument(
        "--fixtures", type=Path, help="read synthetic PCM from this ZIP"
    )
    fixtures.add_argument(
        "--write-fixtures", type=Path, help="generate synthetic PCM into this ZIP"
    )
    parser.add_argument("--output", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args()
    if args.cross_check and not args.question_model:
        parser.error("--cross-check requires --question-model")
    if args.model is None and args.write_fixtures is None:
        parser.error(
            "Provide --model for the benchmark or --write-fixtures to generate audio only."
        )

    trials = corpus(args.suite)
    if args.fixtures:
        clips, rate = read_fixtures(args.fixtures, trials, args.rate)
    else:
        rate = args.rate or 16000
        clips = {trial.id: fixture(trial, rate) for trial in trials}
    if args.write_fixtures:
        write_fixtures(args.write_fixtures, trials, clips, rate)
    if args.model:
        result = benchmark(
            args.model,
            args.baseline,
            rate,
            trials,
            clips,
            args.question_model,
            cross_check=args.cross_check,
        )
        report = json.dumps(result, indent=2) + "\n"
        if args.output:
            args.output.write_text(report, encoding="utf-8")
        else:
            print(report, end="")


if __name__ == "__main__":
    main()
