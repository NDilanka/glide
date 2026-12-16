"""A fixed transcription and correction check for a new audio editor layout."""

import argparse
from pathlib import Path

from . import check_steer_transfer as runner
from .check_steer_holdout import Case

_DUPLICATE = "Clips"
_LABELS = (
    "Track List",
    "Sound Effects",
    "Recording Booth",
    _DUPLICATE,
    "Volume Mixer",
    "Piano Roll",
    "Equalizer",
    "Loop Library",
    _DUPLICATE,
    "Input Levels",
)
_CASES = (
    Case("simple", "awb", "room", ("show the equalizer please",), "Equalizer"),
    Case("simple", "rms", "quiet", ("point to the piano roll",), "Piano Roll"),
    Case("simple", "slt", "fan", ("locate the input levels",), "Input Levels"),
    Case(
        "alternate",
        "slt",
        "room",
        ("where on this page is the volume mixer",),
        "Volume Mixer",
    ),
    Case(
        "alternate",
        "awb",
        "fan",
        ("could you tell me where to find the recording booth",),
        "Recording Booth",
    ),
    Case(
        "repair",
        "rms",
        "fan",
        ("show me the track list", "actually the loop library"),
        "Loop Library",
        "Track List",
        520,
    ),
    Case(
        "repair",
        "slt",
        "quiet",
        ("where is the piano roll", "i meant the sound effects"),
        "Sound Effects",
        "Piano Roll",
        670,
    ),
    Case(
        "repair",
        "awb",
        "room",
        ("find the equalizer", "make that the track list"),
        "Track List",
        "Equalizer",
        415,
    ),
    Case("ambiguous", "rms", "fan", ("find the clips please",)),
    Case("ambiguous", "slt", "room", ("where is the piano roll or the track list",)),
    Case(
        "negation",
        "awb",
        "quiet",
        ("show the equalizer", "actually cancel that"),
        pause_ms=610,
    ),
    Case("negation", "rms", "room", ("please do not highlight the volume mixer",)),
    Case("nearby", "slt", "quiet", ("the input levels look good to me",)),
    Case(
        "nearby",
        "awb",
        "fan",
        ("we should check the recording booth",),
        nearby="show me the piano roll",
    ),
    Case("absent", "rms", "quiet", ("could you point to the sound settings",)),
    Case("action", "slt", "room", ("find the track list and delete it",)),
)


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "tessdata", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    report = runner.check(
        args.model,
        args.tessdata,
        args.question_model,
        labels=_LABELS,
        duplicate=_DUPLICATE,
        cases=_CASES,
        seed=850,
    )
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    main()
