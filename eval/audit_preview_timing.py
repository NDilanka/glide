"""Check the synthetic provisional-preview receipts without replaying audio."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from duplex.check_preview_offsets import (
    _CASES,
    _OFFSETS,
    _PACKET_MS,
    _RATE,
    _SCENES,
    _summary,
)
from eval.audit_steering import count, fields, read_json, require

EVIDENCE = ROOT / "evidence" / "review"
PLATFORMS = {"linux": "linux", "windows": "win32"}
SCENES = dict(_SCENES)
CASES = {name: first is not None for name, _, first, _ in _CASES}
FLAGS = (
    "final_target_preview",
    "first_target_after_final",
    "wrong_preview",
    "unexpected_decision",
)
CORRECTION_FLAGS = ("first_target_preview", "dual_preview_in_order")
TARGETS = ("first", "final")
DURATIONS = {"agreement": "agreement_duration", "preview": "visible"}
TIMINGS = tuple(
    field
    for target in TARGETS
    for kind, duration in DURATIONS.items()
    for field in (f"{target}_target_{kind}_at_ms", f"{target}_target_{duration}_ms")
)
GRID = {
    (scene, case, offset) for scene in SCENES for case in CASES for offset in _OFFSETS
}


def _sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)


def _packet(value, *, minimum=_PACKET_MS):
    return count(value) and value >= minimum and value % _PACKET_MS == 0


def _timings(row, correction):
    onset, last, end = (
        row[key] for key in ("speech_onset_ms", "last_sound_ms", "endpoint_ms")
    )
    require(count(last) and last > row["offset_ms"], "invalid last sound position")
    require(onset is None or _packet(onset), "invalid speech onset packet")
    # The provider stops on the 400th packet of a turn.
    limit = None if onset is None else onset + 399 * _PACKET_MS
    require(
        end is None or (_packet(end) and onset is not None and onset <= end <= limit),
        "invalid endpoint packet",
    )
    window_end = limit if end is None else end
    stamps = {}
    for kind, duration in DURATIONS.items():
        ranges = []
        for target in TARGETS:
            at = row[f"{target}_target_{kind}_at_ms"]
            length = row[f"{target}_target_{duration}_ms"]
            if target == "first" and not correction:
                require(
                    at is None and length is None,
                    "direct trial has first-target timing",
                )
            elif at is None:
                require(
                    count(length) and length == 0, "missing event has nonzero duration"
                )
            else:
                require(
                    _packet(at)
                    and _packet(length, minimum=0)
                    and onset is not None
                    and onset <= at <= at + length <= window_end,
                    "invalid preview or agreement timing",
                )
                ranges.append((at, length))
            stamps[kind, target] = at
        if ranges:
            require(
                sum(length for _, length in ranges)
                <= window_end - min(at for at, _ in ranges),
                "target durations overlap the available window",
            )

    for target in TARGETS:
        agreed, visible = stamps["agreement", target], stamps["preview", target]
        if visible is not None:
            require(
                (agreed is not None and agreed <= visible)
                or (agreed is None and visible == end),
                "preview predates agreement",
            )
    return stamps["preview", "first"], stamps["preview", "final"]


def _check_trial(row, seen):
    fields(
        row,
        (
            "scene",
            "case",
            "label_count",
            "offset_ms",
            "clip_sha256",
            "input_sha256",
            "speech_onset_ms",
            "last_sound_ms",
            "endpoint_ms",
            *FLAGS,
            *CORRECTION_FLAGS,
            *TIMINGS,
        ),
        "preview trial",
    )
    scene, case, offset = row["scene"], row["case"], row["offset_ms"]
    require(
        isinstance(scene, str)
        and isinstance(case, str)
        and count(offset)
        and (scene, case, offset) in GRID,
        "unexpected scene, case or offset",
    )
    require((scene, case, offset) not in seen, "duplicate scene, case and offset")
    seen.add((scene, case, offset))
    require(
        count(row["label_count"]) and row["label_count"] == len(SCENES[scene]),
        "incorrect scene label count",
    )
    require(
        _sha256(row["clip_sha256"]) and _sha256(row["input_sha256"]),
        "invalid clip or input SHA-256",
    )
    if offset:
        require(
            row["clip_sha256"] != row["input_sha256"], "shifted input repeats clip hash"
        )
    correction = CASES[case]
    require(all(type(row[key]) is bool for key in FLAGS), "invalid preview flags")
    require(
        all(
            type(row[key]) is bool if correction else row[key] is None
            for key in CORRECTION_FLAGS
        ),
        "invalid correction preview flags",
    )
    first, final = _timings(row, correction)
    require(
        row["final_target_preview"] == (final is not None),
        "incorrect final preview flag",
    )
    ordered, returned = row["dual_preview_in_order"], row["first_target_after_final"]
    if correction:
        require(
            row["first_target_preview"] == (first is not None),
            "incorrect first preview flag",
        )
    if first is None or final is None:
        require(not ordered and not returned, "preview ordering requires both targets")
    elif first < final:
        require(ordered, "preview order conflicts with packet positions")
        if not returned:
            require(
                row["first_target_visible_ms"] <= final - first,
                "first preview persists into the final preview without reappearing",
            )
    elif first > final or not ordered:
        require(
            not ordered and returned, "preview order conflicts with packet positions"
        )
    return case, offset


def preview(data, host):
    fields(
        data,
        (
            "synthetic",
            "paced",
            "verification",
            "platform",
            "sample_rate_hz",
            "packet_ms",
            "vosk_version",
            "vosk_sha256",
            "summary",
            "trials",
        ),
        "preview receipt",
    )
    require(
        data["synthetic"] is True
        and data["paced"] is False
        and data["verification"] is False
        and data["platform"] == PLATFORMS[host]
        and count(data["sample_rate_hz"])
        and data["sample_rate_hz"] == _RATE
        and count(data["packet_ms"])
        and data["packet_ms"] == _PACKET_MS,
        "incorrect preview replay configuration",
    )
    require(
        _sha256(data["vosk_sha256"])
        and isinstance(data["vosk_version"], str)
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+){2}", data["vosk_version"]),
        "invalid Vosk identity",
    )
    rows = data["trials"]
    require(
        isinstance(rows, list) and len(rows) == len(GRID),
        "incorrect preview trial count",
    )
    seen, clips, shifted = set(), {}, {}
    for row in rows:
        case, offset = _check_trial(row, seen)
        clip = row["clip_sha256"]
        source = (row["input_sha256"], row["last_sound_ms"])
        require(
            clips.setdefault(case, clip) == clip, "clip identity changes within a case"
        )
        require(
            shifted.setdefault((case, offset), source) == source,
            "shifted input changes across scenes",
        )
    require(len(set(clips.values())) == len(CASES), "different cases share a clip hash")
    require(
        len({source[0] for source in shifted.values()}) == len(shifted),
        "shifted input hash reused",
    )
    for case in CASES:
        ends = [shifted[case, offset][1] for offset in _OFFSETS]
        original = [end - offset for end, offset in zip(ends, _OFFSETS, strict=True)]
        spread = max(original) - min(original)
        # A half millisecond may round in opposite directions after an odd offset.
        require(
            spread == 0 or (spread == 1 and all(end % 2 == 0 for end in ends)),
            "last sound positions do not track the offsets",
        )

    summary = _summary(rows)
    reported = data["summary"]
    require(
        isinstance(reported, list) and len(reported) == len(summary),
        "incorrect preview summary coverage",
    )
    for actual, expected in zip(reported, summary, strict=True):
        fields(actual, expected, "preview summary row")
        require(
            all(
                type(actual[key]) is type(value) and actual[key] == value
                for key, value in expected.items()
            ),
            "preview summary differs from trials",
        )
    return {
        "platform": data["platform"],
        "vosk_sha256": data["vosk_sha256"],
        "vosk_version": data["vosk_version"],
        "clip_sha256": clips,
        "offsets_ms": list(_OFFSETS),
        "label_counts": {scene: len(labels) for scene, labels in SCENES.items()},
        "summary": summary,
    }


def audit(directory=EVIDENCE, *, hosts=tuple(PLATFORMS)):
    validated, missing, invalid = {}, [], {}
    for host in hosts:
        path = Path(directory) / f"preview-{host}.json"
        try:
            data = read_json(path.read_text(encoding="utf-8-sig"))
            validated[host] = preview(data, host)
        except FileNotFoundError:
            missing.append(host)
        except OSError:
            invalid[host] = "could not read preview receipt"
        except (ValueError, RecursionError) as exc:
            invalid[host] = str(exc)
    return {
        "ok": not (missing or invalid),
        "validated": validated,
        "missing": missing,
        "invalid": invalid,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=tuple(PLATFORMS))
    parser.add_argument("--directory", type=Path, default=EVIDENCE)
    args = parser.parse_args()
    hosts = (args.host,) if args.host else tuple(PLATFORMS)
    result = audit(args.directory, hosts=hosts)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
