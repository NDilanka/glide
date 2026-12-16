"""Compare both one-shot review verifiers on the same six synthetic boards.

Replay is unpaced. The input is streamed through ReviewStream in both modes
and no control action runs. Saved CheckedStream receipts identify the fixtures
and are reported separately from the fresh primary baseline.
"""

import argparse
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic

from eval.audit_voice_action import FLAGS, GROUPS, TRANSFER_GROUPS, TRIAL_METADATA
from eval.audit_voice_action import holdout as validate_reference

from . import check_asr_screen as screen
from .check_steer_holdout import _FRAME_BYTES, _FRAME_MS, Case, _score, _summary
from .parakeet import _ASSETS
from .stream_types import Scene

_TRANSFER_BOARDS = {"fresh", "studio", "transfer"}


@dataclass(frozen=True)
class Board:
    name: str
    scene: Scene
    cases: tuple[Case, ...]
    clips: tuple[bytes, ...]
    hashes: dict
    reference: dict


def _card(name, fixture, tessdata):
    if name in {"fresh", "studio"}:
        return screen.check_steer_transfer._read_card(
            tessdata, fixture._LABELS, fixture._DUPLICATE
        )
    return fixture._read_card(tessdata)


def _boards(tessdata, model_hashes):
    boards = []
    for name, seed, fixture in screen._BOARDS:
        reference = screen._reference(f"{name}-new-linux.json")
        groups = TRANSFER_GROUPS if name in _TRANSFER_BOARDS else GROUPS
        validate_reference(reference, groups=groups)
        if any(reference[key] != value for key, value in model_hashes.items()):
            raise ValueError("Base models differ from the recorded Linux benchmark.")
        scene, pixels = _card(name, fixture, tessdata)
        clips, pcm = screen._board_cases(name, seed, fixture)
        if pixels != reference["card_pixels_sha256"] or pcm != reference["pcm_sha256"]:
            raise ValueError("Synthetic screen or PCM differs from the reference.")
        boards.append(
            Board(
                name,
                scene,
                fixture._CASES,
                tuple(clip.pcm for clip in clips),
                {"pcm_sha256": pcm, "card_pixels_sha256": pixels},
                reference,
            )
        )
    if sum(len(board.clips) for board in boards) != 120:
        raise ValueError("Expected all 120 generated board clips.")
    return boards


def _replay_board(board, model, primary, paired, replay, stream_factory):
    before, after = [], []
    for index, (case, pcm, reference) in enumerate(
        zip(board.cases, board.clips, board.reference["trials"], strict=True), 1
    ):
        scene = replace(board.scene, revision=index)
        duration = len(pcm) // _FRAME_BYTES * _FRAME_MS
        for verifier, rows in ((primary, before), (paired, after)):
            start = monotonic()
            events = replay(model, verifier, scene, pcm, stream_factory=stream_factory)
            row = _score(
                case, index, events, duration, round((monotonic() - start) * 1000)
            )
            if any(row[key] != reference[key] for key in TRIAL_METADATA):
                raise ValueError("Replay trial metadata differs from the reference.")
            rows.append((row, sum(event.kind == "end" for event in events)))
    return before, after


def _counts(scored):
    rows = [row for row, _ in scored]
    positive = _summary([row for row in rows if row["positive"]])
    positive["missed"] = positive["clips"] - positive["correct_final"]
    return {
        "positive": positive,
        "control": _summary([row for row in rows if not row["positive"]]),
        "all": _summary(rows),
    }


def _comparison(before, after):
    differences = {}
    for (old, _), (new, _) in zip(before, after, strict=True):
        for flag in FLAGS:
            if old[flag] != new[flag]:
                changes = differences.setdefault(flag, {"gained": [], "lost": []})
                changes["gained" if new[flag] else "lost"].append(old["case"])
    return {
        "primary": _counts(before),
        "paired": _counts(after),
        "changed_flags": differences,
        "non_single_end": {
            mode: [
                {"case": row["case"], "ends": ends} for row, ends in rows if ends != 1
            ]
            for mode, rows in (("primary", before), ("paired", after))
        },
    }


def check(model_path, tessdata, question_model, parakeet_path):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .check_confirmed_steering import replay
    from .paired_review import PairedVerifier
    from .parakeet import Parakeet
    from .review_stream import ReviewStream
    from .steer_verify import Verifier

    models = {
        "vosk_sha256": model_digest(model_path),
        "whisper_sha256": model_digest(question_model),
    }
    boards = _boards(tessdata, models)
    SetLogLevel(-2)
    model = Model(str(model_path.resolve()))
    primary = Verifier(question_model)
    paired = PairedVerifier(primary, Parakeet(parakeet_path))
    results = {}
    all_before, all_after = [], []
    for board in boards:
        before, after = _replay_board(
            board, model, primary, paired, replay, ReviewStream
        )
        all_before.extend(before)
        all_after.extend(after)
        results[board.name] = {
            **board.hashes,
            "checked_stream_reference": board.reference["summary"],
            **_comparison(before, after),
        }
    return {
        "synthetic": True,
        "device": "cpu",
        "paced": False,
        "control_actions": False,
        "stream": "ReviewStream",
        "reference_stream": "CheckedStream",
        "sample_rate": 24000,
        "frame_ms": _FRAME_MS,
        **models,
        "parakeet_assets": _ASSETS,
        "summary": {"primary": _counts(all_before), "paired": _counts(all_after)},
        "boards": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "tessdata", "question-model", "parakeet-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    stderr = os.dup(2)
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
            result = check(
                args.model, args.tessdata, args.question_model, args.parakeet_model
            )
    except Exception as exc:  # noqa: BLE001 - do not print model paths or speech text
        print(
            json.dumps({"check_failure": "paired_boards", "error": type(exc).__name__})
        )
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
