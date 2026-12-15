"""Score saved synthetic Whisper transcripts at another segment-confidence threshold."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from voice.check_hands_free import survey
from voice.experiments.whisper_survey import ReplayOnly


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("detail", type=Path)
    parser.add_argument("--threshold", type=float, required=True)
    args = parser.parse_args()
    rows = iter(json.loads(line) for line in args.detail.read_text().splitlines())
    voice = ReplayOnly(None, args.threshold, None)

    def replay(_):
        row = next(rows)
        if row["armed"] != voice.armed:
            raise ValueError("Saved rows do not match the survey order")
        voice.classify(row["text"], row["confidence"])

    with (
        patch.object(voice, "replay", replay),
        patch("voice.check_cancel.synth", return_value=np.zeros(1)),
    ):
        for holdout in (False, True):
            print(
                json.dumps(
                    {
                        "suite": "holdout" if holdout else "survey",
                        "threshold": args.threshold,
                    }
                )
            )
            survey(voice, holdout=holdout)
    if next(rows, None) is not None:
        raise ValueError("Extra saved utterances")


if __name__ == "__main__":
    main()
