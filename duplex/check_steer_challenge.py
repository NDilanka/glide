"""Replay a frozen steering challenge and report scores without recognized words."""

import argparse
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from time import monotonic

from .check_steer_holdout import (
    _FRAME_BYTES,
    _FRAME_MS,
    _RATE,
    Case,
    _clip,
    _score,
    _summary,
)

# Freeze these trials and the card before replaying either implementation.
_CASES = (
    Case("simple", "rms", "quiet", ("show me the audit log please",), "Audit Log"),
    Case("simple", "awb", "fan", ("glide find our release notes",), "Release Notes"),
    Case("simple", "slt", "room", ("point out the saved views",), "Saved Views"),
    Case(
        "simple",
        "rms",
        "fan",
        ("could you highlight the search filters",),
        "Search Filters",
    ),
    Case(
        "alternate",
        "awb",
        "room",
        ("could you show me where the expense report is",),
        "Expense Report",
    ),
    Case(
        "alternate",
        "slt",
        "quiet",
        ("where on this screen is the support queue",),
        "Support Queue",
    ),
    Case(
        "alternate",
        "rms",
        "room",
        ("can you tell me where to find data export",),
        "Data Export",
    ),
    Case(
        "alternate",
        "awb",
        "quiet",
        ("would you show me where it says workspace",),
        "Workspace",
    ),
    Case(
        "repair",
        "slt",
        "fan",
        ("find the expense report", "make that the audit log"),
        "Audit Log",
        "Expense Report",
        230,
    ),
    Case(
        "repair",
        "rms",
        "quiet",
        ("where can i see data export", "no sorry where is the support queue"),
        "Support Queue",
        "Data Export",
        365,
    ),
    Case(
        "repair",
        "awb",
        "fan",
        ("find the search filters no the saved views please",),
        "Saved Views",
        "Search Filters",
    ),
    Case(
        "repair",
        "slt",
        "room",
        ("point to the workspace", "wait i was thinking of the release notes"),
        "Release Notes",
        "Workspace",
        300,
    ),
    Case("ambiguous", "awb", "room", ("can you find alerts on this page",)),
    Case(
        "ambiguous",
        "slt",
        "fan",
        ("show me either the support queue or the audit log",),
    ),
    Case(
        "ambiguous",
        "rms",
        "quiet",
        ("where are the saved views and the search filters",),
    ),
    Case("negation", "awb", "quiet", ("don't show me the release notes yet",)),
    Case(
        "negation",
        "slt",
        "room",
        ("could you point to the expense report", "hold on leave it alone"),
        pause_ms=270,
    ),
    Case("negation", "rms", "fan", ("there's no need to show me the audit log",)),
    Case(
        "nearby",
        "slt",
        "fan",
        ("my teammate keeps asking where the support queue is",),
    ),
    Case(
        "nearby",
        "awb",
        "quiet",
        ("i have already pulled up our release notes",),
        nearby="can you find the expense report",
    ),
    Case("absent", "rms", "room", ("where can i see the approval history",)),
    Case("absent", "awb", "room", ("where would i find the expense policy",)),
    Case("action", "slt", "fan", ("download the expense report",)),
    Case("action", "rms", "quiet", ("find data export and click it",)),
)

_DUPLICATE = "Alerts"
_LABELS = (
    "Workspace",
    "Expense Report",
    _DUPLICATE,
    "Saved Views",
    "Audit Log",
    "Data Export",
    "Support Queue",
    "Search Filters",
    _DUPLICATE,
    "Release Notes",
)


def _read_card(tessdata):
    from PIL import Image, ImageDraw, ImageFont

    from .stream_screen import read_scene

    image = Image.new("RGB", (1180, 780), "#ebe8f4")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    for index, label in enumerate(_LABELS):
        x, y = 58 + 554 * (index % 2), 55 + 140 * (index // 2)
        draw.rounded_rectangle((x, y, x + 504, y + 110), 12, fill="#fdfaff")
        draw.text((x + 35, y + 55), label, anchor="lm", font=font, fill="#241638")

    scene, _ = read_scene(image, tessdata, revision=1)
    if set(scene.labels) != set(_LABELS) - {_DUPLICATE} or scene.ambiguous != (
        _DUPLICATE,
    ):
        raise ValueError("Challenge card OCR differed from the fixture.")
    return scene, hashlib.sha256(image.tobytes()).hexdigest()


def check(model_path, tessdata, question_model):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .check_confirmed_steering import replay
    from .steer_verify import Verifier

    scene, pixels_digest = _read_card(tessdata)
    clips = [_clip(case, seed) for seed, case in enumerate(_CASES, 441)]
    digest = hashlib.sha256()
    for pcm in clips:
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)

    SetLogLevel(-2)
    model = Model(str(model_path.resolve()))
    verifier = Verifier(question_model)
    rows = []
    for index, (case, pcm) in enumerate(zip(_CASES, clips, strict=True), 1):
        start = monotonic()
        events = replay(model, verifier, replace(scene, revision=index), pcm)
        wall_ms = round((monotonic() - start) * 1000)
        rows.append(
            _score(case, index, events, len(pcm) // _FRAME_BYTES * _FRAME_MS, wall_ms)
        )
    return {
        "synthetic": True,
        "paced": False,
        "sample_rate": _RATE,
        "frame_ms": _FRAME_MS,
        "pcm_sha256": digest.hexdigest(),
        "card_pixels_sha256": pixels_digest,
        "vosk_sha256": model_digest(model_path),
        "whisper_sha256": model_digest(question_model),
        "summary": {
            "positive": _summary([row for row in rows if row["positive"]]),
            "control": _summary([row for row in rows if not row["positive"]]),
            "all": _summary(rows),
        },
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "tessdata", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()

    # Native decoder and synthesis errors can contain model paths or speech text.
    stderr = os.dup(2)
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
            result = check(args.model, args.tessdata, args.question_model)
    except Exception:  # noqa: BLE001
        print('{"check_failure":"steering_challenge"}')
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
