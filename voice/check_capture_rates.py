"""Compare decode rates on the same filtered synthetic attended-prompt waveforms."""

import argparse
import json
from contextlib import closing
from pathlib import Path

import numpy as np

from .challenge import _MeasuredSession, _pcm, _resample
from .check_codeword import cases


def run(model, spotter):
    rows = []
    with closing(
        _MeasuredSession(
            model, vocabulary="catalog", spotter_model=spotter, codeword_stop=True
        )
    ) as session:
        for speaker, level, phrase, pcm in cases("original"):
            if phrase not in {"red panda", "red panel", "red pandas"}:
                continue
            row = {"speaker": speaker, "level": level, "phrase": phrase}
            for rate in (16000, 44100):
                clip = _pcm(
                    _resample(np.frombuffer(pcm, dtype="<i2"), 16000, rate)
                ).tobytes()
                hit, _, label = session.measure(clip, rate)
                row[str(rate)] = label if hit else None
            rows.append(row)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--spotter-model", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.model, args.spotter_model), indent=2))
