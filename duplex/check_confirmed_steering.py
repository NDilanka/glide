"""Run the two-model streaming decision on identical synthetic requests and controls."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from vosk import Model, SetLogLevel

from voice.check_generalization import model_digest
from voice.test_followup import synthesize_question

from .check_steering_comparison import CASES, FRAME_BYTES, RATE, SPEAKERS
from .checked_stream import CheckedStream
from .local_stream import _words
from .steer_verify import Verifier
from .stream_screen import read_scene, test_card


def replay(model, verifier, scene, pcm, *, stream_factory=CheckedStream):
    stream = stream_factory(model, verifier, consent=True)
    events = []
    try:
        stream.scene(scene)
        for index in range(0, len(pcm), FRAME_BYTES):
            stream.audio(pcm[index : index + FRAME_BYTES])
            events.extend(stream.poll())
        until = monotonic() + 20
        while not any(e.kind == "end" for e in events) and monotonic() < until:
            if stream._active_check is None:
                break
            sleep(0.01)
            events.extend(stream.poll())
        return events
    finally:
        stream.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "tessdata", "question-model"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    SetLogLevel(-2)
    model = Model(str(args.model.resolve()))
    verifier = Verifier(args.question_model)
    scene, _ = read_scene(test_card(), args.tessdata, 1)
    if set(scene.labels) != {
        "Menu",
        "Toolbar",
        "Calendar",
        "Settings",
        "Downloads",
        "Messages",
    }:
        raise ValueError("Incomplete OCR")
    rows = []
    digest = hashlib.sha256()
    for i, (group, phrase, expected) in enumerate(CASES, 1):
        for speaker in SPEAKERS:
            pcm = synthesize_question(RATE, phrase, speaker)
            pcm += bytes(-len(pcm) % FRAME_BYTES)
            digest.update(len(pcm).to_bytes(8, "little"))
            digest.update(pcm)
            events = replay(model, verifier, scene, pcm)
            finals = [u.text for u in events if u.kind == "final"]
            last = next((u.text for u in reversed(events) if u.kind == "partial"), "")
            suggestions = [u.text for u in events if u.kind == "suggest"]
            ended = sum(u.kind == "end" for u in events) == 1
            rows.append(
                {
                    "case": i,
                    "group": group,
                    "speaker": speaker,
                    "ended": ended,
                    "exact_words": _words(last) == phrase and ended,
                    "accepted": bool(finals),
                    "correct": ended and finals == ([expected] if expected else []),
                    "wrong_final": any(x != expected for x in finals),
                    "suggested": bool(suggestions),
                    "wrong_suggestion": any(x != expected for x in suggestions),
                }
            )
    counts = {}
    for group in ("repair", "simple", "control", "all"):
        totals = Counter()
        for row in rows:
            if group == "all" or row["group"] == group:
                totals["clips"] += 1
                totals.update({k: v for k, v in row.items() if isinstance(v, bool)})
        counts[group] = dict(totals)
    print(
        json.dumps(
            {
                "synthetic": True,
                "paced": False,
                "pcm_sha256": digest.hexdigest(),
                "whisper_sha256": model_digest(args.question_model),
                "summary": counts,
                "trials": rows,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
