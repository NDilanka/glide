"""Measure one-shot provisional previews across 50 ms audio packet alignments.

All times are packet-end positions in the shifted input, in milliseconds. Visible
durations measure provider events on this audio clock, not browser paint time.
The first target and ordered pair apply only to the correction. The final target
is the last requested label, and its coverage counts only provisional previews.
"""

import argparse
import hashlib
import json
import sys
from importlib.metadata import version
from pathlib import Path

from .check_turns import LABELS
from .review_stream import ReviewStream
from .stream_types import Scene

_RATE = 24000
_PACKET_MS = 50
_PACKET_BYTES = _RATE * 2 * _PACKET_MS // 1000
_OFFSETS = range(0, _PACKET_MS, 5)
_SCENES = (("journal", ("Menu", "Toolbar")), ("expanded", LABELS))
_CASES = (
    ("correction", "show the menu actually the toolbar", "Menu", "Toolbar"),
    ("direct", "show the toolbar", None, "Toolbar"),
)


class _NoVerification:
    def verify(self, pcm, labels):
        return "", ""


def _shifted(clip, offset):
    pcm = bytes(offset * _RATE * 2 // 1000) + clip
    return pcm + bytes(-len(pcm) % _PACKET_BYTES)


def _timing(changes, target, end):
    if target is None:
        return None, None
    start = None
    duration = 0
    for index, (at, value) in enumerate(changes):
        if value == target:
            if start is None:
                start = at
            until = changes[index + 1][0] if index + 1 < len(changes) else end
            duration += until - at
    return start, duration


def _score(previews, agreement, first, target, end):
    first_at, first_duration = _timing(previews, first, end)
    target_at, target_duration = _timing(previews, target, end)
    first_agreed, first_agreement_duration = _timing(agreement, first, end)
    target_agreed, target_agreement_duration = _timing(agreement, target, end)
    # Zero-duration changes within one poll are still emitted events. The
    # duration fields distinguish them from a preview that survived a packet.
    emitted = [value for _, value in previews if value]
    first_index = emitted.index(first) if first in emitted else None
    target_index = emitted.index(target) if target in emitted else None
    return {
        "first_target_preview": first_at is not None if first is not None else None,
        "final_target_preview": target_at is not None,
        "dual_preview_in_order": (
            first_index is not None
            and target_index is not None
            and first_index < target_index
            if first is not None
            else None
        ),
        "first_target_after_final": (
            first in emitted[target_index + 1 :]
            if first is not None and target_index is not None
            else False
        ),
        "wrong_preview": any(
            value and value not in (first, target) for _, value in previews
        ),
        "first_target_agreement_at_ms": first_agreed,
        "first_target_agreement_duration_ms": first_agreement_duration,
        "final_target_agreement_at_ms": target_agreed,
        "final_target_agreement_duration_ms": target_agreement_duration,
        "first_target_preview_at_ms": first_at,
        "first_target_visible_ms": first_duration,
        "final_target_preview_at_ms": target_at,
        "final_target_visible_ms": target_duration,
    }


def _replay(model, labels, first, target, pcm):
    import numpy as np

    stream = ReviewStream(model, _NoVerification(), consent=True)
    previews = []
    agreement = []
    onset = endpoint = None
    decision = False
    elapsed = 0
    try:
        stream.scene(Scene(1, b"", labels))
        for start in range(0, len(pcm), _PACKET_BYTES):
            stream.audio(pcm[start : start + _PACKET_BYTES])
            elapsed += _PACKET_MS
            # Observe the existing agreement after this packet. Querying a
            # decoder's partial result an extra time could perturb the probe.
            agreed = stream._agreed_preview
            if not agreement or agreement[-1][1] != agreed:
                agreement.append((elapsed, agreed))
            checking = stream._active_check is not None
            for event in stream.poll():
                if event.kind == "speech" and onset is None:
                    onset = elapsed
                if event.kind in ("preview", "speech", "clear", "end"):
                    previews.append(
                        (elapsed, event.text if event.kind == "preview" else "")
                    )
                if event.kind in ("final", "suggest"):
                    decision = True
                if event.kind == "end":
                    checking = True
            if checking:
                endpoint = elapsed
                break
    finally:
        stream.close()
    sound = np.flatnonzero(
        np.abs(np.frombuffer(pcm, dtype="<i2").astype(np.int32)) > 60
    )
    return {
        "input_sha256": hashlib.sha256(pcm).hexdigest(),
        "speech_onset_ms": onset,
        "last_sound_ms": round((int(sound[-1]) + 1) * 1000 / _RATE)
        if len(sound)
        else None,
        "endpoint_ms": endpoint,
        "unexpected_decision": decision,
        **_score(previews, agreement, first, target, elapsed),
    }


def _summary(rows):
    summary = []
    for scene, _ in _SCENES:
        for case, _, first, _ in _CASES:
            group = [r for r in rows if r["scene"] == scene and r["case"] == case]
            summary.append(
                {
                    "scene": scene,
                    "case": case,
                    "trials": len(group),
                    "first_target_previews": sum(
                        bool(r["first_target_preview"]) for r in group
                    )
                    if first
                    else None,
                    "final_target_previews": sum(
                        r["final_target_preview"] for r in group
                    ),
                    "ordered_dual_previews": sum(
                        bool(r["dual_preview_in_order"]) for r in group
                    )
                    if first
                    else None,
                    "trials_with_wrong_preview": sum(r["wrong_preview"] for r in group),
                    "trials_with_first_after_final": sum(
                        r["first_target_after_final"] for r in group
                    ),
                    "missing_endpoints": sum(r["endpoint_ms"] is None for r in group),
                    "unexpected_decisions": sum(
                        r["unexpected_decision"] for r in group
                    ),
                }
            )
    return summary


def main():
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest
    from voice.test_followup import synthesize_question

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    SetLogLevel(-2)
    model = Model(str(args.model.resolve()))
    rows = []
    for case, text, first, target in _CASES:
        clip = synthesize_question(_RATE, text, "slt")
        clip_hash = hashlib.sha256(clip).hexdigest()
        for scene, labels in _SCENES:
            for offset in _OFFSETS:
                pcm = _shifted(clip, offset)
                rows.append(
                    {
                        "scene": scene,
                        "label_count": len(labels),
                        "case": case,
                        "offset_ms": offset,
                        "clip_sha256": clip_hash,
                        **_replay(model, labels, first, target, pcm),
                    }
                )
    print(
        json.dumps(
            {
                "synthetic": True,
                "paced": False,
                "verification": False,
                "platform": sys.platform,
                "sample_rate_hz": _RATE,
                "packet_ms": _PACKET_MS,
                "vosk_version": version("vosk"),
                "vosk_sha256": model_digest(args.model),
                "summary": _summary(rows),
                "trials": rows,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
