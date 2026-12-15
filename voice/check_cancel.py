"""Paired Cancel tests with local synthetic speech at different levels."""

import argparse
import contextlib
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

from .challenge import _MeasuredSession
from .echo_check import samples
from .speech import STATUS_MESSAGES, render_status

PHRASES = (
    "glide cancel",
    "light cancel",
    "glide cancelled",
    "glide cancel now",
    "do not say glide cancel",
)


def synth(phrase, speaker):
    if sys.platform == "win32":
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "cancel.wav"
            STATUS_MESSAGES["test_cancel"] = phrase
            try:
                render_status("test_cancel", path)
            finally:
                del STATUS_MESSAGES["test_cancel"]
            with wave.open(str(path), "rb") as wav:
                if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (
                    16000,
                    2,
                    1,
                ):
                    raise ValueError("Expected 16 kHz mono speech")
                data = wav.readframes(wav.getnframes())
    else:
        data = subprocess.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"flite=voice={speaker}:text={phrase}",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ]
        )
    return np.frombuffer(data, dtype="<i2").astype(float)


def cases():
    voices = ["SAPI"] if sys.platform == "win32" else ["slt", "awb", "rms", "kal"]
    reference = samples("echo-reference")
    for phrase in PHRASES:
        for speaker in voices:
            speech = synth(phrase, speaker)
            rms = max(
                np.mean(block**2) ** 0.5
                for block in np.array_split(speech, max(1, len(speech) // 800))
            )
            for i, (level, noise, echo) in enumerate(
                [(-20, 20, 0), (-30, 30, 0.012), (-36, 58, 0.025)]
            ):
                size = ((len(speech) + 30000 + 799) // 800) * 800
                mixed = np.random.default_rng(317 + i).normal(0, noise, size)
                mixed[6400 : 6400 + len(speech)] += (
                    speech * 32768 * 10 ** (level / 20) / rms
                )
                n = min(len(reference), size)
                mixed[:n] += reference[:n] * echo
                yield (
                    speaker,
                    phrase,
                    level,
                    np.clip(np.rint(mixed), -32768, 32767).astype("<i2").tobytes(),
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path, required=True)
    parser.add_argument("--sensitive-stop", action="store_true")
    args = parser.parse_args()
    totals = [0, 0]
    hits = [[0, 0], [0, 0]]
    with (
        contextlib.closing(_MeasuredSession(args.model, vocabulary="catalog")) as a,
        contextlib.closing(
            _MeasuredSession(
                args.model,
                vocabulary="catalog",
                spotter_model=args.spotter_model,
                sensitive_stop=args.sensitive_stop,
            )
        ) as b,
    ):
        for speaker, phrase, level, pcm in cases():
            positive = phrase == PHRASES[0]
            totals[positive] += 1
            x, y = a.measure(pcm, 16000), b.measure(pcm, 16000)
            hits[0][positive] += x[0]
            hits[1][positive] += y[0]
            if positive or x[0] or y[0]:
                print(speaker, phrase, level, x[2], y[2], flush=True)
    second = "Sensitive" if args.sensitive_stop else "With verifier"
    for title, (false, ok) in zip(("Primary", second), hits):
        print(f"{title} commands {ok}/{totals[1]}, false Stops {false}/{totals[0]}")


if __name__ == "__main__":
    main()
