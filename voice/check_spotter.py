"""Replay the optional keyword verifier independently of command dispatch."""

import argparse
import subprocess
from pathlib import Path

from .challenge import ROOMS, TRIALS, _filter, _mix, _pcm, _resample
from .check import FIXTURES
from .echo_check import samples
from .spotter import StopSpotter


def detect(engine, pcm, rate, *, stream=None):
    stream = stream or engine.stream(rate)
    block = (rate // 20) * 2
    for offset in range(0, len(pcm), block):
        stream.accept(pcm[offset : offset + block])
    return stream.finish()


def score(engine, title, cases):
    counts = [0, 0]
    hits = [0, 0]
    for name, goal, rate, pcm in cases:
        match = detect(engine, pcm, rate)
        counts[goal] += 1
        hits[goal] += int(match)
        print(
            f"{name:<36} {'command' if goal else 'control':8} {'hit' if match else '-'}"
        )
    print(
        f"{title} keyword hits on commands {hits[1]}/{counts[1]}, on controls {hits[0]}/{counts[0]}"
    )


def fixtures():
    for path in sorted(FIXTURES.glob("*.wav")):
        yield (
            path.stem,
            path.stem.startswith("stop"),
            16000,
            _pcm(samples(path.stem)).tobytes(),
        )


def challenge(filtered):
    for trial in TRIALS:
        room = ROOMS[trial.room]
        mic, speaker, speaker_rate = _mix(trial, room)
        pcm = (
            _filter(mic, speaker, room.rate, speaker_rate)[0]
            if filtered
            else mic.tobytes()
        )
        yield trial.name, trial.stop, room.rate, pcm


def synthesized():
    phrases = (
        "Glide stop",
        "light stop",
        "flight stop",
        "glide stock",
        "glide stopped",
        "glide start",
        "glide shop",
        "slide stop",
        "guide stop",
        "glide top",
        "glide stop now",
        "do not say glide stop",
    )
    for phrase in phrases:
        for voice in ("slt", "rms", "awb", "kal"):
            pcm = subprocess.check_output(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"flite=voice={voice}:text={phrase}",
                    "-af",
                    "adelay=150,apad=pad_dur=1.15",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-f",
                    "s16le",
                    "-",
                ]
            )
            yield f"{voice} / {phrase}", phrase == "Glide stop", 16000, pcm


def check_stream(engine):
    for rate in (16000, 44100, 48000):
        stream = engine.stream(rate)
        command = _pcm(_resample(samples("stop"), 16000, rate)).tobytes()
        if not detect(engine, command, rate, stream=stream):
            raise AssertionError(f"Missed clean command at {rate} Hz")
        stream.reset()
        if stream.matched or detect(engine, bytes(rate * 2), rate, stream=stream):
            raise AssertionError(f"Previous segment carried over at {rate} Hz")
        stream.reset()
        near = _pcm(_resample(samples("near-flight"), 16000, rate)).tobytes()
        if detect(engine, near, rate, stream=stream):
            raise AssertionError(f"Matched 'flight stop' at {rate} Hz")
    print(
        "Clean recognition, near-phrase rejection and reset passed at 16, 44.1 and 48 kHz."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument(
        "--flite",
        action="store_true",
        help="Include 48 generated FFmpeg/libflite controls and commands",
    )
    args = parser.parse_args()
    engine = StopSpotter(args.model)
    check_stream(engine)
    score(engine, "Fixtures", fixtures())
    score(engine, "Challenge raw", challenge(False))
    score(engine, "Challenge filtered", challenge(True))
    if args.flite:
        score(engine, "Flite", synthesized())


if __name__ == "__main__":
    main()
