"""Check whether a quiet question ends in sustained synthetic background noise."""

import argparse
import hashlib
import itertools
import json
import platform
from pathlib import Path

from .bench_questions import captured_blocks
from .check_capture_load import trial_audio
from .direct_question import DirectQuestion
from .question_verifier import direct_question_verifier

RATE = 44100


def mix(audio, noise_dbfs, seed):
    import numpy as np

    samples = np.frombuffer(audio, dtype="<i2").astype(float)
    block = RATE // 20
    frames = samples[: len(samples) // block * block].reshape(-1, block)
    # Scale the loudest 50 ms of speech to -29 dBFS, then add one second
    # of leading noise and enough noise after speech to exceed the deadline.
    samples *= 32768 * 10 ** (-29 / 20) / frames.std(axis=1).max()
    samples = np.pad(samples, (RATE, 9 * RATE))
    samples += np.random.default_rng(seed).normal(
        0, 32768 * 10 ** (noise_dbfs / 20), len(samples)
    )
    return samples.round().clip(-32768, 32767).astype("<i2").tobytes()


def observe(audio, phrase, engine):
    onset, pre, blocks = captured_blocks(audio, RATE)
    decoded = False

    def probe(*_):
        nonlocal decoded
        decoded = True

    decoder = DirectQuestion(None, RATE, engine, probe=probe)
    answer = None
    elapsed = None
    for frame, part in enumerate(itertools.chain(pre, blocks), start=1):
        answer = decoder.feed(part)
        if decoder.expired:
            elapsed = (frame - len(pre)) * 50
            break
    return {
        "pcm_sha256": hashlib.sha256(audio).hexdigest(),
        "onset": onset is not None,
        "decision_audio_ms": elapsed,
        "decoded": decoded,
        "automatic_exact": answer == phrase if answer else None,
        "draft_exact": decoder.suggestion == phrase if decoder.suggestion else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", required=True, type=Path)
    parser.add_argument("--question-model", required=True, type=Path)
    args = parser.parse_args()
    engine = direct_question_verifier(args.question_model)
    clips = trial_audio(args.fixtures, RATE)
    trials = [
        {
            "noise_dbfs": level,
            "trial": index + 1,
            **observe(mix(audio, level, 471 + index), phrase, engine),
        }
        for level in (-55, -50, -45)
        for index, (phrase, audio) in enumerate(clips)
    ]
    print(
        json.dumps(
            {
                "platform": platform.system(),
                "synthetic": True,
                "hardware": False,
                "input_rate_hz": RATE,
                "peak_speech_dbfs": -29,
                "question_model_id": engine.model_id,
                "decoder_sha256": hashlib.sha256(
                    Path(__file__).with_name("direct_question.py").read_bytes()
                ).hexdigest(),
                "trials": trials,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
