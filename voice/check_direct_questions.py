"""Replay the frozen synthetic question and control corpus through DirectQuestion."""

import argparse
import hashlib
import json
import platform
from functools import partial
from pathlib import Path

from .bench_questions import (
    FRAME_MS,
    PREROLL_MS,
    captured_blocks,
    corpus,
    decode,
    read_fixtures,
)
from .check_generalization import model_digest, score, sha256_file, summarize_group
from .question_verifier import direct_question_verifier


def benchmark(question_model, fixtures):
    from .direct_question import DirectQuestion

    decoder_sha256 = sha256_file(Path(__file__).with_name("direct_question.py"))
    trials = corpus("all")
    clips, rate = read_fixtures(fixtures, trials, None)
    decoder = partial(DirectQuestion, verifier=direct_question_verifier(question_model))
    rows = []
    digest = hashlib.sha256()
    for trial in trials:
        pcm = clips[trial.id]
        digest.update(trial.id.encode("ascii"))
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)
        onset, preroll, following = captured_blocks(pcm, rate)
        expected = trial.phrase if trial.category == "question" else None
        # The shared replay passes only the model, rate and audio to the decoder.
        result = decode(decoder, None, rate, onset, preroll, following, expected)
        rows.append(
            {
                **vars(trial),
                "expected": expected,
                "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
                "onset_audio_ms": onset * FRAME_MS if onset is not None else None,
                "result": score(result, expected),
            }
        )

    questions = [row for row in rows if row["category"] == "question"]
    controls = [row for row in rows if row["category"] != "question"]
    return {
        "platform": platform.system(),
        "synthetic": True,
        "decoder": "DirectQuestion",
        "decoder_sha256": decoder_sha256,
        "verifier": question_model.name,
        "verifier_sha256": model_digest(question_model),
        "fixtures_sha256": digest.hexdigest(),
        "sample_rate": rate,
        "frame_ms": FRAME_MS,
        "preroll_ms": PREROLL_MS,
        "summary": {
            "questions": summarize_group(questions),
            "original_questions": summarize_group(
                [row for row in questions if row["suite"] == "original"]
            ),
            "holdout_questions": summarize_group(
                [row for row in questions if row["suite"] == "holdout"]
            ),
            "controls": summarize_group(controls),
        },
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--question-model", type=Path, required=True, help="local verifier model"
    )
    parser.add_argument(
        "--fixtures", type=Path, required=True, help="frozen PCM fixture ZIP"
    )
    parser.add_argument("--output", type=Path, help="write JSON here instead of stdout")
    args = parser.parse_args()

    report = json.dumps(benchmark(args.question_model, args.fixtures), indent=2)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    else:
        print(report)


if __name__ == "__main__":
    main()
