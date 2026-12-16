"""Score the one-pass Whisper verifier on the same synthetic steering corpus.

Inputs are complete 24 kHz utterances. The expected phrase and target are used
only after verification. The output contains counts and per-clip outcomes.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter

from voice.check_generalization import model_digest
from voice.question_verifier import _whisper_text
from voice.test_followup import synthesize_question

from .check_steering_comparison import CASES, FRAME_BYTES, RATE, SPEAKERS
from .steer_verify import Verifier
from .stream_screen import read_scene, test_card


def benchmark(question_model, tessdata):
    verifier = Verifier(question_model)
    scene, _ = read_scene(test_card(), tessdata, revision=1)
    if any(label not in scene.labels for _, _, label in CASES if label):
        raise RuntimeError("OCR missed a required synthetic target.")
    labels = scene.labels + scene.ambiguous * 2
    summary = {group: Counter() for group in ("repair", "simple", "control", "all")}
    rows = []
    fixture_hash = hashlib.sha256()
    for case_id, (group, phrase, expected) in enumerate(CASES, start=1):
        for speaker in SPEAKERS:
            pcm = synthesize_question(RATE, phrase, speaker)
            pcm += bytes(-len(pcm) % FRAME_BYTES)
            fixture_hash.update(len(pcm).to_bytes(8, "little"))
            fixture_hash.update(pcm)
            start = perf_counter()
            transcript, target = verifier.verify(pcm, labels)
            elapsed_ms = round((perf_counter() - start) * 1000)
            outcome = {
                "transcribed": bool(transcript),
                "accepted": bool(target),
                "correct_intent": target == (expected or ""),
                "wrong_final": bool(target and target != expected),
                "exact_words": _whisper_text(transcript) == phrase,
                "rejected_positive": bool(expected and not target),
            }
            for name in (group, "all"):
                summary[name].update(outcome, clips=1)
            rows.append(
                {
                    "case": case_id,
                    "group": group,
                    "speaker": speaker,
                    "decode_ms": elapsed_ms,
                    **outcome,
                }
            )
    return {
        "synthetic": True,
        "sample_rate": RATE,
        "clips": len(rows),
        "ocr_labels": len(scene.labels),
        "whisper_sha256": model_digest(question_model),
        "pcm_sha256": fixture_hash.hexdigest(),
        "ocr_png_sha256": hashlib.sha256(scene.png).hexdigest(),
        "verifier_sha256": model_digest(Path(__file__).with_name("steer_verify.py")),
        "summary": summary,
        "p50_decode_ms": median(row["decode_ms"] for row in rows),
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--question-model", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    payload = json.dumps(benchmark(args.question_model, args.tessdata), indent=2)
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)


if __name__ == "__main__":
    main()
