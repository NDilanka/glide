"""Compare a distinct spoken stop phrase with Glide stop under the attended prompt."""

import argparse
import hashlib
import io
import json
import subprocess
import sys
import wave
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .challenge import _filter, _MeasuredSession, _pcm, _resample
from .check_cancel import synth
from .session import STOP_CODEWORD, STOP_COMMAND
from .speech import render_status


def espeak(phrase, speaker):
    wav = subprocess.check_output(
        ["espeak-ng", "--stdout", "-v", speaker, "-s", "154", phrase]
    )
    with wave.open(io.BytesIO(wav)) as stream:
        data = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
        return _resample(data, stream.getframerate(), 16000).astype(float)


def cases(suite):
    with TemporaryDirectory() as folder:
        path = Path(folder) / "check.wav"
        render_status("audio_check", path)
        with wave.open(str(path)) as stream:
            data = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
            playback = _pcm(
                _resample(data, stream.getframerate(), 16000)[:64000] * 10 ** (-14 / 20)
            )
    configs = {
        "original": (
            ("slt", "awb"),
            (-26, -32),
            60,
            7241,
            ((1291, 0.68), (1607, -0.20)),
            (
                "red panel",
                "red panda bear",
                "the red panda",
                "they said red panda",
                "red pandas",
            ),
        ),
        "holdout": (
            ("kal", "rms"),
            (-29, -34),
            77,
            7282,
            ((2213, 0.76), (2573, 0.17), (2803, -0.12)),
            (
                "bread and butter",
                "red bandana",
                "I saw a red panda today",
                "red panda is sleeping",
                "do not say red panda",
            ),
        ),
        "stress": (
            ("en-gb-x-rp", "en-us+f3"),
            (-30, -33),
            71,
            17429,
            ((1503, 0.63), (2197, -0.23), (2901, 0.10)),
            (
                "bread pan",
                "a red pendant",
                "red panda habitat",
                "have you read panda stories",
                "red panda [pause] went home",
            ),
        ),
    }
    voices, levels, noise, seed, paths, controls = configs[suite]
    render = espeak if suite == "stress" else synth
    if sys.platform == "win32":
        voices, render = ("SAPI",), synth
    for i, speaker in enumerate(voices):
        for phrase in (
            STOP_COMMAND,
            STOP_CODEWORD,
            *controls,
            "speaker only",
            "speaker codeword",
        ):
            if "[pause]" in phrase:
                first, last = phrase.split(" [pause] ")
                speech = np.concatenate(
                    (render(first, speaker), np.zeros(14400), render(last, speaker))
                )
            else:
                speech = render(
                    STOP_CODEWORD if phrase == "speaker codeword" else phrase, speaker
                )
            chunk_energy = [
                np.mean(b**2)
                for b in np.array_split(speech, max(1, len(speech) // 800))
            ]
            for j, level in enumerate(levels):
                ref = playback
                if phrase == "speaker codeword":
                    ref = _pcm(speech * 0.5)
                rng = np.random.default_rng(seed + i + 10 * j)
                mic = rng.normal(0, noise, 88000)
                for delay, gain in paths:
                    mic[delay : delay + len(ref)] += gain * ref
                if not phrase.startswith("speaker "):
                    start = 8760
                    mic[start : start + len(speech)] += speech * (
                        32768 * 10 ** (level / 20) / max(chunk_energy) ** 0.5
                    )
                filtered, _ = _filter(_pcm(mic), ref, 16000, 16000)
                yield speaker, level, phrase, filtered


def run(model, spotter, suite):
    options = {"vocabulary": "catalog", "spotter_model": spotter, "diagnostics": True}
    digest = hashlib.sha256()
    rows = []
    with (
        closing(_MeasuredSession(model, **options)) as baseline,
        closing(_MeasuredSession(model, **options, codeword_stop=True)) as enabled,
    ):
        for speaker, level, phrase, pcm in cases(suite):
            digest.update(pcm)
            row = {"speaker": speaker, "level": level, "phrase": phrase}
            for label, session in (("default", baseline), ("enabled", enabled)):
                hit, _, timing = session.measure(pcm, 16000)
                row[label] = timing if hit else None
            rows.append(row)
    return {
        "suite": suite,
        "pcm_sha256": digest.hexdigest(),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path, required=True)
    parser.add_argument(
        "--suite", choices=("original", "holdout", "stress"), default="original"
    )
    args = parser.parse_args()
    print(json.dumps(run(args.model, args.spotter_model, args.suite), indent=2))
