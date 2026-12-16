"""Replay a frozen synthetic steering holdout and emit scores without speech text."""

import argparse
import hashlib
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from time import monotonic


@dataclass(frozen=True)
class Case:
    group: str
    speaker: str
    room: str
    parts: tuple[str, ...]
    target: str = ""
    initial: str = ""
    pause_ms: int = 0
    nearby: str = ""


# Freeze these examples before measuring either implementation.
_CASES = (
    Case("simple", "slt", "quiet", ("where is the invoice",), "Invoice"),
    Case("simple", "awb", "fan", ("find an invoice",), "Invoice"),
    Case("simple", "rms", "room", ("can you find me a roadmap",), "Roadmap"),
    Case("simple", "slt", "fan", ("please show me the inventory",), "Inventory"),
    Case("alternate", "awb", "quiet", ("would you point to the receipts",), "Receipts"),
    Case(
        "alternate",
        "rms",
        "fan",
        ("show me where the activity feed is",),
        "Activity Feed",
    ),
    Case(
        "alternate",
        "slt",
        "room",
        ("could you tell me where the inventory is",),
        "Inventory",
    ),
    Case(
        "alternate",
        "awb",
        "room",
        ("could you show me the help center please",),
        "Help Center",
    ),
    Case(
        "repair",
        "slt",
        "quiet",
        ("show me the receipts", "no i mean the invoice"),
        "Invoice",
        "Receipts",
        210,
    ),
    Case(
        "repair",
        "awb",
        "room",
        ("point to the inventory", "actually the shortcuts"),
        "Shortcuts",
        "Inventory",
        330,
    ),
    Case(
        "repair",
        "rms",
        "fan",
        ("find the roadmap", "sorry the activity feed"),
        "Activity Feed",
        "Roadmap",
        390,
    ),
    Case(
        "repair",
        "slt",
        "fan",
        ("where is the batch", "actually where is the help center"),
        "Help Center",
        "Batch",
        260,
    ),
    Case("ambiguous", "slt", "quiet", ("could you point to the archives",)),
    Case("ambiguous", "awb", "fan", ("show me the roadmap or the shortcuts",)),
    Case("ambiguous", "rms", "room", ("find the activity feed and the help center",)),
    Case("negation", "awb", "room", ("please do not point to the shortcuts",)),
    Case(
        "negation",
        "rms",
        "quiet",
        ("show me the roadmap", "actually never mind"),
        pause_ms=280,
    ),
    Case("negation", "slt", "fan", ("i do not need you to find the inventory",)),
    Case("nearby", "awb", "quiet", ("she asked me to find the activity feed",)),
    Case(
        "nearby",
        "rms",
        "room",
        ("the invoice should be ready by friday",),
        nearby="could you show me the invoice",
    ),
    Case("absent", "slt", "quiet", ("where is the badge",)),
    Case("absent", "awb", "fan", ("show me the broad map",)),
    Case("action", "rms", "room", ("open the inventory",)),
    Case("action", "slt", "room", ("find the invoice and send it",)),
)

_LABELS = (
    "Invoice",
    "Roadmap",
    "Receipts",
    "Shortcuts",
    "Activity Feed",
    "Help Center",
    "Inventory",
    "Batch",
    "Archives",
    "Archives",
)
_RATE = 24_000
_FRAME_MS = 50
_FRAME_BYTES = _RATE * _FRAME_MS * 2 // 1000


def _practice_card():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1100, 760), "#e4eaf1")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((41, 39, 1058, 720), 25, fill="white")
    font = ImageFont.load_default(size=42)
    for index, label in enumerate(_LABELS):
        x, y = 83 + 487 * (index % 2), 77 + 125 * (index // 2)
        draw.rounded_rectangle((x, y, x + 443, y + 92), 15, fill="#f1f5fc")
        draw.text((x + 28, y + 46), label, anchor="lm", font=font, fill="#162340")
    return image


def _read_card(tessdata):
    from .stream_screen import read_scene

    image = _practice_card()
    scene, _ = read_scene(image, tessdata, revision=1)
    if set(scene.labels) != set(_LABELS) - {"Archives"} or scene.ambiguous != (
        "Archives",
    ):
        raise ValueError("Holdout card OCR differed from the fixture.")
    return scene, hashlib.sha256(image.tobytes()).hexdigest()


def _clip(case, seed):
    import numpy as np

    from voice.test_followup import synthesize_question

    def samples(ms):
        return _RATE * ms // 1000

    def speech(line, speaker):
        pcm = synthesize_question(_RATE, line, speaker)
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.int32)
        active = np.flatnonzero(np.abs(audio) > 60)
        if not len(active):
            raise ValueError("Holdout synthesis returned silence.")
        return audio[max(0, active[0] - samples(25)) : active[-1] + samples(26)]

    audio = np.zeros(samples(260 + 2100), dtype=np.int32)
    cursor = samples(260)
    parts = [speech(line, case.speaker) for line in case.parts]
    audio = np.pad(audio, (0, sum(map(len, parts)) + samples(case.pause_ms)))
    for part in parts:
        audio[cursor : cursor + len(part)] = part
        cursor += len(part) + samples(case.pause_ms)

    if case.nearby:
        background = speech(case.nearby, "slt")
        offset = samples(520)
        audio[offset : offset + len(background)] += background // 6

    if case.room == "room":
        delay = samples(38)
        dry = audio.copy()
        audio = dry * 3 // 5
        audio[delay:] += dry[:-delay] // 4

    if case.room != "quiet":
        # A seeded, low-passed noise bed continues through onset, pauses and tail.
        rng = np.random.default_rng(seed)
        level = 190 if case.room == "fan" else 100
        noise = rng.integers(-level, level + 1, len(audio) + 2, dtype=np.int32)
        audio += (noise[:-2] + noise[1:-1] + noise[2:]) // 3

    pcm = np.clip(audio, -32768, 32767).astype("<i2").tobytes()
    return pcm + bytes(-len(pcm) % _FRAME_BYTES)


def _score(case, case_id, events, duration, wall_ms):
    from .local_stream import _words

    finishes = sum(event.kind == "end" for event in events)
    speeches = sum(event.kind == "speech" for event in events)
    previews = [event.text for event in events if event.kind == "preview"]
    finals = [event.text for event in events if event.kind == "final"]
    suggestions = [event.text for event in events if event.kind == "suggest"]
    words = next(
        (
            event.text
            for event in reversed(events)
            if event.kind == "partial" and event.text != "Checking speech locally…"
        ),
        "",
    )
    allowed_previews = {label for label in (case.target, case.initial) if label}
    complete = speeches == finishes == 1
    return {
        "case": case_id,
        "group": case.group,
        "positive": bool(case.target),
        "speaker": case.speaker,
        "room": case.room,
        "clip_ms": duration,
        "wall_ms": wall_ms,
        "complete": complete,
        "multiple_turns": speeches > 1 or finishes > 1,
        "exact_words": _words(words) == _words(" ".join(case.parts)),
        "previewed": bool(previews),
        "wrong_preview": any(label not in allowed_previews for label in previews),
        "accepted": bool(finals),
        "correct_final": complete and bool(case.target) and finals == [case.target],
        "wrong_label": any(label != case.target for label in finals),
        "abstained": complete and not finals and not suggestions,
        "suggested": bool(suggestions),
        "correct_suggestion": bool(case.target) and suggestions == [case.target],
        "wrong_suggestion": any(label != case.target for label in suggestions),
    }


def _summary(rows):
    timing = [row["wall_ms"] for row in rows]
    counts = {
        name: sum(row[name] for row in rows)
        for name, value in rows[0].items()
        if isinstance(value, bool) and name != "positive"
    }
    return {
        "clips": len(rows),
        **counts,
        "wall_p50_ms": round(median(timing)),
        "wall_max_ms": max(timing),
    }


def check(model_path, tessdata, question_model):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .check_confirmed_steering import replay
    from .steer_verify import Verifier

    scene, pixels_digest = _read_card(tessdata)
    clips = [_clip(case, index) for index, case in enumerate(_CASES, 1)]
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
        print('{"check_failure":"steering_holdout"}')
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
