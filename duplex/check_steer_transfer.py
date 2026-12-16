"""Score a frozen 16-clip transfer corpus without emitting speech or button labels."""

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

# Freeze the card and trials before either provider runs.
_CASES = (
    Case("simple", "slt", "quiet", ("show the field notes",), "Field Notes"),
    Case("simple", "rms", "room", ("point at weather radar",), "Weather Radar"),
    Case("simple", "awb", "fan", ("find route builder for me",), "Route Builder"),
    Case(
        "alternate",
        "slt",
        "fan",
        ("can you tell me where the sensor readings are",),
        "Sensor Readings",
    ),
    Case(
        "alternate",
        "rms",
        "quiet",
        ("on this page where is the service schedule",),
        "Service Schedule",
    ),
    Case(
        "repair",
        "awb",
        "room",
        ("show me site photos", "no i meant survey results"),
        "Survey Results",
        "Site Photos",
        185,
    ),
    Case(
        "repair",
        "slt",
        "quiet",
        ("please find the route builder", "actually can you point to the map layers"),
        "Map Layers",
        "Route Builder",
        620,
    ),
    Case(
        "repair",
        "rms",
        "fan",
        ("where's weather radar", "wait show the field notes instead"),
        "Field Notes",
        "Weather Radar",
        325,
    ),
    Case("ambiguous", "awb", "quiet", ("would you locate checklists",)),
    Case("ambiguous", "rms", "room", ("find either route builder or map layers",)),
    Case("negation", "slt", "fan", ("please don't show the service schedule",)),
    Case(
        "negation",
        "awb",
        "room",
        ("point to the site photos", "actually scratch that"),
        pause_ms=305,
    ),
    Case(
        "nearby",
        "rms",
        "quiet",
        ("nina wants to know where the field notes went",),
    ),
    Case(
        "nearby",
        "awb",
        "fan",
        ("those sensor readings look normal",),
        nearby="show me survey results",
    ),
    Case("absent", "slt", "room", ("show me the terrain legend",)),
    Case("action", "rms", "quiet", ("locate the weather radar and turn it on",)),
)

_DUPLICATE = "Checklists"
_LABELS = (
    "Map Layers",
    "Field Notes",
    "Weather Radar",
    _DUPLICATE,
    "Service Schedule",
    "Survey Results",
    "Sensor Readings",
    "Site Photos",
    _DUPLICATE,
    "Route Builder",
)


def _read_card(tessdata, labels=_LABELS, duplicate=_DUPLICATE):
    from PIL import Image, ImageDraw, ImageFont

    from .stream_screen import read_scene

    image = Image.new("RGB", (1460, 720), "#ede8e3")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=43)
    for index, label in enumerate(labels):
        x, y = 52 + 460 * (index % 3), 64 + 150 * (index // 3)
        draw.rounded_rectangle((x, y, x + 424, y + 112), 18, fill="#fffaf6")
        draw.text((x + 25, y + 56), label, anchor="lm", font=font, fill="#3d271a")

    scene, _ = read_scene(image, tessdata, revision=1)
    if set(scene.labels) != set(labels) - {duplicate} or scene.ambiguous != (
        duplicate,
    ):
        raise ValueError("Transfer card OCR differed from the fixture.")
    return scene, hashlib.sha256(image.tobytes()).hexdigest()


def check(
    model_path,
    tessdata,
    question_model,
    *,
    labels=_LABELS,
    duplicate=_DUPLICATE,
    cases=_CASES,
    seed=641,
):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .check_confirmed_steering import replay
    from .steer_verify import Verifier

    scene, pixels_digest = _read_card(tessdata, labels, duplicate)
    clips = [_clip(case, index) for index, case in enumerate(cases, seed)]
    digest = hashlib.sha256()
    for pcm in clips:
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)

    SetLogLevel(-2)
    model = Model(str(model_path.resolve()))
    verifier = Verifier(question_model)
    rows = []
    for index, (case, pcm) in enumerate(zip(cases, clips, strict=True), 1):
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
        print('{"check_failure":"steering_transfer"}')
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
