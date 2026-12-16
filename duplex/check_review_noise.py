"""Replay one-shot reviews with noise levels that fluctuate during the pause."""

import argparse
import hashlib
import json
from pathlib import Path
from time import monotonic, sleep

from .check_steer_holdout import Case, _clip
from .review_stream import ReviewStream
from .steer_verify import Verifier
from .stream_types import Scene

PROFILES = {"gated": (0, 1, 4, 6, 3), "varying": (17, 22, 40, 67, 70, 58, 29, 19)}
TRIALS = (
    ("request", ("show the menu",), "Menu"),
    ("repair", ("show the menu", "actually the toolbar"), "Toolbar"),
    ("cancel", ("show the menu", "actually never mind"), ""),
    ("negate", ("do not show the menu",), ""),
    ("noise", (), ""),
)


def stimulus(parts, levels):
    import numpy as np

    case = Case("clip", "slt", "quiet", parts, pause_ms=950 if len(parts) > 1 else 0)
    speech = (
        np.frombuffer(_clip(case, 99), dtype="<i2").astype(float)
        if parts
        else np.zeros(24000)
    )
    last = np.flatnonzero(np.abs(speech) > 60)
    audio = np.pad(speech, (0, 24000 * 5))
    rng = np.random.default_rng(928)
    for frame, i in enumerate(range(0, len(audio), 1200)):
        block = audio[i : i + 1200]
        block += rng.normal(0, levels[frame % len(levels)], len(block))
    pcm = np.clip(audio, -32768, 32767).astype("<i2").tobytes()
    return pcm, int(last[-1] + 1) if len(last) else 0


def replay(model, verifier, trial, profile):
    kind, parts, target = trial
    pcm, last = stimulus(parts, PROFILES[profile])
    stream = ReviewStream(model, verifier, consent=True)
    events = []
    endpoint = None
    try:
        stream.scene(Scene(1, b"test", ("Menu", "Toolbar")))
        for start in range(0, len(pcm), 2400):
            stream.audio(pcm[start : start + 2400].ljust(2400, bytes(1)))
            if endpoint is None and stream._active_check:
                endpoint = (start + 2400) // 48
            events.extend(stream.poll())
        until = monotonic() + 20
        while stream._active_check and monotonic() < until:
            events.extend(stream.poll())
            sleep(0.01)
        if stream._active_check:
            raise TimeoutError("Verification timed out.")
    finally:
        stream.close()
    finals = [e.text for e in events if e.kind == "final"]
    starts = sum(e.kind == "speech" for e in events)
    ends = sum(e.kind == "end" for e in events)
    suggestions = sum(e.kind == "suggest" for e in events)
    correct = finals == ([target] if target else [])
    passed = (
        starts == ends == int(bool(parts))
        and correct
        and not suggestions
        and (not parts or endpoint is not None and endpoint * 24 > last)
    )
    return {
        "kind": kind,
        "profile": profile,
        "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
        "last_sound_ms": round(last / 24),
        "endpoint_ms": endpoint,
        "duration_ms": len(pcm) // 48,
        "starts": starts,
        "ends": ends,
        "finals": len(finals),
        "wrong_final": any(name != target for name in finals),
        "suggestions": suggestions,
        "passed": passed,
    }


def main():
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--question-model", required=True, type=Path)
    args = parser.parse_args()
    SetLogLevel(-2)
    model = Model(str(args.model.resolve()))
    verifier = Verifier(args.question_model)
    rows = [replay(model, verifier, t, p) for t in TRIALS for p in PROFILES]
    print(
        json.dumps(
            {
                "synthetic": True,
                "paced": False,
                "vosk_sha256": model_digest(args.model),
                "whisper_sha256": model_digest(args.question_model),
                "trials": rows,
            }
        )
    )


if __name__ == "__main__":
    main()
