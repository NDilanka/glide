"""Evaluate a fresh, frozen synthetic steering corpus using the holdout scoring."""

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

# Freeze these requests and controls before replaying either implementation.
_CASES = (
    Case("simple", "rms", "fan", ("locate the drafts",), "Drafts"),
    Case("simple", "slt", "room", ("find a status page",), "Status Page"),
    Case("simple", "awb", "quiet", ("highlight billing please",), "Billing"),
    Case("simple", "rms", "quiet", ("point to the team directory",), "Team Directory"),
    Case(
        "alternate",
        "slt",
        "fan",
        ("can you locate the usage chart for me",),
        "Usage Chart",
    ),
    Case(
        "alternate",
        "awb",
        "room",
        ("where can i find the reading list",),
        "Reading List",
    ),
    Case(
        "alternate",
        "rms",
        "quiet",
        ("would you mind showing me the watchlist",),
        "Watchlist",
    ),
    Case(
        "alternate", "slt", "room", ("please tell me where the orders are",), "Orders"
    ),
    Case(
        "repair",
        "awb",
        "fan",
        ("find the drafts", "i mean the reading list"),
        "Reading List",
        "Drafts",
        175,
    ),
    Case(
        "repair",
        "rms",
        "quiet",
        ("where can i find billing", "no wait the usage chart"),
        "Usage Chart",
        "Billing",
        405,
    ),
    Case(
        "repair",
        "slt",
        "room",
        ("locate the status page", "oh sorry the team directory"),
        "Team Directory",
        "Status Page",
        295,
    ),
    Case(
        "repair",
        "awb",
        "fan",
        ("can you highlight orders", "actually i meant the watchlist"),
        "Watchlist",
        "Orders",
        235,
    ),
    Case("ambiguous", "rms", "room", ("locate bookings please",)),
    Case("ambiguous", "slt", "quiet", ("could you highlight billing or orders",)),
    Case("ambiguous", "awb", "fan", ("point to the status page and the usage chart",)),
    Case("negation", "rms", "quiet", ("never highlight the drafts",)),
    Case(
        "negation",
        "slt",
        "fan",
        ("can you find the team directory", "no wait forget it"),
        pause_ms=350,
    ),
    Case("negation", "awb", "room", ("please avoid highlighting the reading list",)),
    Case(
        "nearby", "rms", "fan", ("emma asked where she could find the team directory",)
    ),
    Case(
        "nearby",
        "awb",
        "room",
        ("i left the reading list on my desk",),
        nearby="please locate the reading list",
    ),
    Case("absent", "slt", "room", ("where is the building",)),
    Case("absent", "rms", "quiet", ("please show me the reading test",)),
    Case("action", "awb", "fan", ("delete the drafts",)),
    Case("action", "rms", "quiet", ("find the orders and open the details",)),
)

_LABELS = (
    "Team Directory",
    "Bookings",
    "Usage Chart",
    "Status Page",
    "Watchlist",
    "Drafts",
    "Orders",
    "Reading List",
    "Billing",
    "Bookings",
)


def _read_card(tessdata):
    from PIL import Image, ImageDraw, ImageFont

    from .stream_screen import read_scene

    image = Image.new("RGB", (1320, 730), "#e9ebe4")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((38, 38, 1281, 691), 24, fill="#fffcf5")
    font = ImageFont.load_default(size=42)
    for index, label in enumerate(_LABELS):
        x, y = 75 + 406 * (index % 3), 86 + 149 * (index // 3)
        draw.rounded_rectangle((x, y, x + 357, y + 99), 11, fill="#f0ece0")
        draw.text((x + 24, y + 50), label, anchor="lm", font=font, fill="#292410")

    scene, _ = read_scene(image, tessdata, revision=1)
    if set(scene.labels) != set(_LABELS) - {"Bookings"} or scene.ambiguous != (
        "Bookings",
    ):
        raise ValueError("Confirmatory card OCR differed from the fixture.")
    return scene, hashlib.sha256(image.tobytes()).hexdigest()


def check(model_path, tessdata, question_model):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .check_confirmed_steering import replay
    from .steer_verify import Verifier

    scene, pixels_digest = _read_card(tessdata)
    clips = [_clip(case, seed) for seed, case in enumerate(_CASES, 241)]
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
        print('{"check_failure":"steering_unseen"}')
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
