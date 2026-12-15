"""Paired interruption checks on identical 50 ms blocks, without audio devices."""

import argparse
import contextlib
import hashlib
import io
import json
import subprocess
import sys
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np

from .challenge import ROOMS, TRIALS, _filter, _MeasuredSession, _mix, _pcm, _resample
from .check_cancel import cases, synth
from .echo_check import samples


class PriorDecoder:
    def _candidate(self, *args, **kwargs):
        candidate = super()._candidate(*args, **kwargs)
        candidate.rescorer = None
        return candidate


class PriorSession(PriorDecoder, _MeasuredSession):
    pass


def holdouts():
    reference = samples("echo-reference")
    phrases = (
        "glide stop",
        "glide cancel",
        "glide stops",
        "glide cancelled",
        "glide candle",
        "glide stock",
        "please don't say glide stop",
        "they said glide cancel yesterday",
        "flight cancel",
        "light stop",
        "glide stop at the corner",
        "there is nothing to cancel",
    )
    voices = ("SAPI",) if sys.platform == "win32" else ("en-gb-x-rp", "en-us+f3")
    for v, voice in enumerate(voices):
        for p, phrase in enumerate(phrases):
            if sys.platform == "win32":
                speech = synth(phrase, voice)
            else:
                wav = subprocess.check_output(
                    [
                        "espeak-ng",
                        "--stdout",
                        "-v",
                        voice,
                        "-s",
                        str(150 + 22 * v),
                        phrase,
                    ]
                )
                with wave.open(io.BytesIO(wav)) as stream:
                    source = np.frombuffer(
                        stream.readframes(stream.getnframes()), "<i2"
                    )
                    speech = _resample(source, stream.getframerate(), 16000)
            for i, gain in enumerate((0.09, 0.30)):
                size = (
                    (max(len(reference), len(speech) + 6000) + 20000) // 800 + 1
                ) * 800
                mic = np.random.default_rng(9471 + p * 11 + v * 3 + i).normal(
                    0, 70, size
                )
                mic[6000 : 6000 + len(speech)] += speech * gain
                for lag, echo in ((1283, 0.54), (1823, -0.15)):
                    mic[lag : lag + len(reference)] += reference * echo
                filtered, _ = _filter(_pcm(mic), _pcm(reference), 16000, 16000)
                yield f"{voice}/{p}/{i}", p < 2, filtered, 16000
    # The exact command is present only in the speaker reference.
    for source in ("stop", "cancel"):
        ref = _pcm(samples(source))
        mic = np.pad(ref.astype(float) * 0.75, (1737, 16000))
        filtered, _ = _filter(_pcm(mic), ref, 16000, 16000)
        yield "self/" + source, False, filtered, 16000


def challenges():
    for trial in TRIALS:
        room = ROOMS[trial.room]
        mic, ref, rate = _mix(trial, room)
        filtered, _ = _filter(mic, ref, room.rate, rate)
        yield trial.name, trial.stop, filtered, room.rate


def room_variants():
    # New paths reuse existing source voices to isolate room variation.
    for i in range(3):
        for trial in TRIALS:
            if trial.room not in {"reflective", "moving"}:
                continue
            room = ROOMS[trial.room]
            room = replace(
                room,
                direct_ms=room.direct_ms + (9, -13, 17)[i],
                direct_gain=room.direct_gain * (0.88, 1.05, 1.12)[i],
                noise_rms=room.noise_rms * (1.20, 0.83, 1.11)[i],
                reflections=tuple(
                    (lag + i + 2, g * 1.06) for lag, g in room.reflections
                ),
            )
            trial = replace(trial, seed=15213 + 113 * i + trial.seed)
            mic, reference, rate = _mix(trial, room)
            filtered, _ = _filter(mic, reference, room.rate, rate)
            yield f"{trial.name}/{i}", trial.stop, filtered, room.rate


def cancel_set():
    for voice, phrase, level, pcm in cases():
        yield f"{voice}/{phrase}/{level}", phrase == "glide cancel", pcm, 16000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument(
        "--suite", choices=("challenge", "cancel", "holdout", "rooms"), required=True
    )
    args = parser.parse_args()
    create = {
        "challenge": challenges,
        "cancel": cancel_set,
        "holdout": holdouts,
        "rooms": room_variants,
    }[args.suite]
    options = {"vocabulary": "catalog", "spotter_model": args.spotter_model}
    counts = [[0, 0], [0, 0]]
    totals = [0, 0]
    changed = []
    digest = hashlib.sha256()
    with (
        contextlib.closing(PriorSession(args.model, **options)) as prior,
        contextlib.closing(_MeasuredSession(args.model, **options)) as current,
    ):
        for name, intended, pcm, rate in create():
            a = prior.measure(pcm, rate)
            b = current.measure(pcm, rate)
            digest.update(pcm)
            totals[intended] += 1
            counts[0][intended] += a[0]
            counts[1][intended] += b[0]
            if a[0] != b[0]:
                changed.append(
                    {"case": name, "intended": intended, "before": a[2], "after": b[2]}
                )
    print(
        json.dumps(
            {
                "suite": args.suite,
                "pcm_sha256": digest.hexdigest(),
                "controls": totals[0],
                "commands": totals[1],
                "baseline": {"hits": counts[0][1], "false": counts[0][0]},
                "current": {"hits": counts[1][1], "false": counts[1][0]},
                "changed": changed,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
