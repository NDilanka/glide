"""Screen one local ASR backend on synthetic clips with oracle utterance boundaries.

Decoding is unpaced. The same text parser evaluates each full-clip transcript.
No live recognition pipeline, control action, or transcript output is involved.
"""

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import perf_counter

from . import (
    check_steer_challenge,
    check_steer_fresh,
    check_steer_holdout,
    check_steer_studio,
    check_steer_transfer,
    check_steer_unseen,
    check_voice_transfer,
    parakeet,
)
from .local_stream import _words
from .steer_consensus import _reading, _unsafe

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence" / "review"
_RATE = 24000
_FRAME_BYTES = 2400
_BOARDS = (
    ("fresh", 1059, check_steer_fresh),
    ("holdout", 1, check_steer_holdout),
    ("studio", 850, check_steer_studio),
    ("unseen", 241, check_steer_unseen),
    ("challenge", 441, check_steer_challenge),
    ("transfer", 641, check_steer_transfer),
)
# csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26
# revision 672fbf1b30579d6585301139bb363f42a0ad4a24, streaming INT8 assets.
_ZIPFORMER_ASSETS = {
    "encoder": (
        "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx",
        "563fde436d16cf7607cf408cd6b30909819d03162652ef389c2450ced3f45ac1",
    ),
    "decoder": (
        "decoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx",
        "98da299f471e38bb4e1a8df579b8cc9122d6039576a77e357b3c60f17dd83b02",
    ),
    "joiner": (
        "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx",
        "d944208d660d67c8d72cd2acaeac971fa5ceb8c80e76c1968148846fedd6e297",
    ),
    "tokens": (
        "tokens.txt",
        "49e3c2646595fd907228b3c6787069658f67b17377c60aeb8619c4551b2316fb",
    ),
}


@dataclass(frozen=True)
class Clip:
    suite: str
    case: int
    labels: tuple[str, ...]
    expected: str
    target: str
    pcm: bytes
    baseline_exact: bool | None = None
    baseline_correct: bool | None = None


def _verified_zipformer(model_dir):
    paths = {}
    for role, (name, expected) in _ZIPFORMER_ASSETS.items():
        asset = model_dir / name
        if asset.is_symlink() or not asset.is_file():
            raise FileNotFoundError(
                "Expected streaming Zipformer asset is unavailable."
            )
        with asset.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != expected:
            raise ValueError("Streaming Zipformer asset verification failed.")
        paths[role] = str(asset)
    return paths


def _zipformer_recognizer(model_dir):
    paths = _verified_zipformer(model_dir)
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **paths,
        num_threads=1,
        sample_rate=16000,
        feature_dim=80,
        decoding_method="greedy_search",
        provider="cpu",
    )


def _zipformer_text(recognizer, pcm):
    import numpy as np

    stream = recognizer.create_stream()
    for start in range(0, len(pcm), _FRAME_BYTES):
        block = np.frombuffer(pcm[start : start + _FRAME_BYTES], dtype="<i2")
        stream.accept_waveform(_RATE, block.astype(np.float32) / 32768)
        while recognizer.is_ready(stream):
            recognizer.decode_stream(stream)
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return recognizer.get_result(stream).strip()


def _reference(name):
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8-sig"))


def _board_cases(name, seed, fixture):
    reference = _reference(f"{name}-new-linux.json")
    digest = hashlib.sha256()
    clips = []
    for index, (case, row) in enumerate(
        zip(fixture._CASES, reference["trials"], strict=True), 1
    ):
        pcm = check_steer_holdout._clip(case, seed + index - 1)
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)
        if (
            row["case"],
            row["group"],
            row["positive"],
            row["speaker"],
            row["room"],
            row["clip_ms"],
        ) != (
            index,
            case.group,
            bool(case.target),
            case.speaker,
            case.room,
            len(pcm) // 48,
        ):
            raise ValueError("Reference board trials differ from the fixture.")
        clips.append(
            Clip(
                name,
                index,
                fixture._LABELS,
                " ".join(case.parts),
                case.target,
                pcm,
                row["exact_words"],
                row["correct_final"],
            )
        )
    signature = digest.hexdigest()
    if signature != reference["pcm_sha256"]:
        raise ValueError("Board PCM differs from the recorded Linux fixture.")
    return clips, signature


def _espeak_cases():
    clips, key = check_voice_transfer.prepare()
    hashes = [
        {"id": ident, "sha256": check_voice_transfer._sha(pcm)} for ident, pcm in clips
    ]
    signature = check_voice_transfer._digest(hashes)
    reference = _reference("voices-linux.json")
    if signature != reference["input_sha256"]:
        raise ValueError("eSpeak PCM differs from the recorded Linux fixture.")
    ordinals = {ident: index for index, ident in enumerate(key, 1)}
    cases = check_voice_transfer.CASES
    labels = check_voice_transfer.LABELS + check_voice_transfer.AMBIGUOUS * 2
    return [
        Clip(
            "espeak",
            n,
            labels,
            " ".join(cases[(n - 1) % len(cases)][1]),
            key[ident][3],
            pcm,
        )
        for ident, pcm in clips
        for n in (ordinals[ident],)
    ], signature


def _dataset():
    clips, signatures = [], {}
    for name, seed, fixture in _BOARDS:
        board, signatures[name] = _board_cases(name, seed, fixture)
        clips.extend(board)
    voices, signatures["espeak"] = _espeak_cases()
    clips.extend(voices)
    return clips, signatures


def _score(clip, text, wall_ms):
    names = [(_words(label).replace(" ", ""), label) for label in clip.labels]
    selected, requested = _reading(text, names)
    if not requested or _unsafe(text, names):
        selected = ""
    return {
        "suite": clip.suite,
        "case": clip.case,
        "positive": bool(clip.target),
        "exact_words": _words(text) == _words(clip.expected),
        "parsed_target": bool(selected),
        "correct_target": bool(selected) and selected == clip.target,
        "wrong_target": bool(selected) and selected != clip.target,
        "baseline_exact_words": clip.baseline_exact,
        "baseline_correct_final": clip.baseline_correct,
        "decode_ms": wall_ms,
    }


def _summary(rows):
    return {
        "clips": len(rows),
        "positives": sum(row["positive"] for row in rows),
        "controls": sum(not row["positive"] for row in rows),
        **{
            key: sum(bool(row[key]) for row in rows)
            for key in (
                "exact_words",
                "parsed_target",
                "correct_target",
                "wrong_target",
            )
        },
        "control_target_parses": sum(
            row["parsed_target"] and not row["positive"] for row in rows
        ),
        "decode_median_ms": median(row["decode_ms"] for row in rows),
    }


def evaluate(transcribe, clips):
    rows = []
    for clip in clips:
        started = perf_counter()
        text = transcribe(clip.pcm)
        rows.append(_score(clip, text, round((perf_counter() - started) * 1000)))
    return {
        "summary": {
            "all": _summary(rows),
            "flite": _summary([row for row in rows if row["suite"] != "espeak"]),
            "espeak": _summary([row for row in rows if row["suite"] == "espeak"]),
        },
        "by_suite": {
            name: _summary([row for row in rows if row["suite"] == name])
            for name in dict.fromkeys(row["suite"] for row in rows)
        },
        "trials": rows,
    }


def check(backend, model_dir):
    if backend == "zipformer":
        recognizer = _zipformer_recognizer(model_dir)

        def transcribe(pcm):
            return _zipformer_text(recognizer, pcm)

        assets = dict(_ZIPFORMER_ASSETS.values())
    elif backend == "parakeet":
        transcribe = parakeet.Parakeet(model_dir).transcribe
        assets = parakeet._ASSETS
    else:
        raise ValueError("Pick one supported ASR backend.")
    clips, signatures = _dataset()
    return {
        "backend": backend,
        "device": "cpu",
        "synthetic": True,
        "paced": False,
        "oracle_utterance_boundaries": True,
        "pipeline": False,
        "control_actions": False,
        "asset_sha256": assets,
        "input_sha256": signatures,
        **evaluate(transcribe, clips),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("zipformer", "parakeet"), required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    stderr = os.dup(2)
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
            report = check(args.backend, args.model_dir)
    except Exception as exc:  # noqa: BLE001 - do not print native errors or utterances
        print(json.dumps({"check_failure": "asr_screen", "error": type(exc).__name__}))
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
