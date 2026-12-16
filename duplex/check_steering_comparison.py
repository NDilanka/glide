"""Compare steering and DirectQuestion on identical offline Flite audio and OCR.

The raw-transcript comparison applies the same visible-label resolver to both
models. A second comparison applies it only to questions DirectQuestion would
release automatically and compares those to the steering provider's final
events. DirectQuestion was designed for questions during playback and has no
native pointing interface. Model loading, playback and wall-clock scheduling
are outside this decoder replay.
"""

import argparse
import hashlib
import json
from collections import Counter
from functools import partial
from itertools import islice
from pathlib import Path

from voice.bench_questions import SPEAKERS, captured_blocks, decode
from voice.check_generalization import model_digest
from voice.direct_question import DirectQuestion
from voice.question_verifier import QuestionVerifier
from voice.test_followup import synthesize_question

from .local_stream import LocalStream, _index, _resolve, _words
from .stream_screen import read_scene, test_card

RATE = 24000
FRAME_BYTES = RATE // 20 * 2
# Include repairs, equivalent wh-questions, bare imperatives and controls.
CASES = (
    ("repair", "show the menu actually the toolbar", "Toolbar"),
    ("repair", "where is the menu actually the toolbar", "Toolbar"),
    ("repair", "where is the calendar no i mean settings", "Settings"),
    ("repair", "can you show me the toolbar actually the menu", "Menu"),
    ("simple", "where is the calendar", "Calendar"),
    ("simple", "find the calendar", "Calendar"),
    ("control", "do not show the menu", None),
    ("control", "we talked about the calendar", None),
    ("control", "show the messages and the menu", None),
    ("control", "where is the fridge", None),
)


def _steering(model, scene, pcm):
    stream = LocalStream(model, consent=True)
    transcripts = []
    finals = []
    current = ""
    try:
        stream.scene(scene)
        for offset in range(0, len(pcm), FRAME_BYTES):
            stream.audio(pcm[offset : offset + FRAME_BYTES])
            for event in stream.poll():
                if event.kind == "partial":
                    current = event.text
                elif event.kind == "final":
                    finals.append(event.text)
                elif event.kind == "end":
                    transcripts.append(current)
                    current = ""
    finally:
        stream.close()
    return transcripts, finals


def _direct(verifier, pcm):
    raw = []
    decoder = partial(
        DirectQuestion, verifier=verifier, probe=lambda _, words: raw.append(words)
    )
    onset, preroll, following = captured_blocks(pcm, RATE)
    if onset is not None:
        # The legacy benchmark appends eight seconds for expiry checks. Confine
        # its decoder to the same real packet sequence supplied to steering.
        following = islice(following, len(pcm) // FRAME_BYTES - onset)
    # The historical harness's expected argument affects only its status field,
    # not decoding or the offered transcript. This comparison scores separately.
    result = decode(decoder, None, RATE, onset, preroll, following, None)
    accepted = result.get("transcript")
    return raw, [accepted] if accepted else [], bool(result.get("suggestion"))


def _resolved(transcripts, targets):
    return [label for text in transcripts if (label := _resolve(text, targets))]


def _scores(transcripts, finals, expected_words, expected_label, targets):
    raw_targets = _resolved(transcripts, targets)
    expected = [expected_label] if expected_label is not None else []
    return {
        "transcribed": any(transcripts),
        "exact_words": _words(" ".join(transcripts)) == expected_words,
        "raw_transcript_intent_correct": raw_targets == expected,
        "automatic_intent_correct": finals == expected,
        "automatic_target_emitted": bool(finals),
        "wrong_target_emitted": any(label != expected_label for label in finals),
    }


def _summaries(rows):
    summary = {}
    for group in ("repair", "simple", "control", "all"):
        subset = [r for r in rows if group == "all" or r["group"] == group]
        counts = {"clips": len(subset)}
        for name in ("vosk", "direct_whisper"):
            totals = Counter()
            for row in subset:
                totals.update(row[name])
            counts[name] = dict(totals)
        summary[group] = counts
    return summary


def compare(model_path, question_model, tessdata):
    from vosk import Model, SetLogLevel

    if not model_path.is_dir() or not question_model.is_file():
        raise ValueError("Supply extracted local Vosk and Whisper model paths.")
    scene, _ = read_scene(test_card(), tessdata, revision=1)
    targets = _index(scene.labels, scene.ambiguous)
    if any(label not in scene.labels for _, _, label in CASES if label):
        raise RuntimeError("OCR missed a required synthetic target.")
    SetLogLevel(-2)
    model = Model(str(model_path))
    verifier = QuestionVerifier(question_model)
    rows = []
    fixture_hash = hashlib.sha256()
    for case_id, (group, phrase, label) in enumerate(CASES, start=1):
        for speaker in SPEAKERS:
            pcm = synthesize_question(RATE, phrase, speaker)
            pcm += bytes(-len(pcm) % FRAME_BYTES)
            fixture_hash.update(len(pcm).to_bytes(8, "little"))
            fixture_hash.update(pcm)
            words, finals = _steering(model, scene, pcm)
            raw, accepted, suggestion = _direct(verifier, pcm)
            rows.append(
                {
                    "case": case_id,
                    "group": group,
                    "speaker": speaker,
                    "vosk": _scores(words, finals, phrase, label, targets),
                    "direct_whisper": {
                        **_scores(
                            raw, _resolved(accepted, targets), phrase, label, targets
                        ),
                        "suggestion_offered": suggestion,
                    },
                }
            )
    return {
        "synthetic": True,
        "sample_rate": RATE,
        "frame_ms": 50,
        "ocr_labels": len(scene.labels),
        "pcm_sha256": fixture_hash.hexdigest(),
        "ocr_png_sha256": hashlib.sha256(scene.png).hexdigest(),
        "vosk_sha256": model_digest(model_path),
        "whisper_sha256": model_digest(question_model),
        "summary": _summaries(rows),
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--question-model", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(
        compare(args.model, args.question_model, args.tessdata), indent=2
    )
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    else:
        print(report)


if __name__ == "__main__":
    main()
