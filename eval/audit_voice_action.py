"""Validate saved steering holdout receipts and compare old and new within each host."""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import confirmed, count, fields, read_json, require

EVIDENCE = ROOT / "evidence" / "voice-action"
HOSTS = ("linux", "windows")
VERSIONS = ("old", "new")
HASHES = ("pcm_sha256", "card_pixels_sha256", "vosk_sha256", "whisper_sha256")
TRIAL_METADATA = ("case", "group", "positive", "speaker", "room", "clip_ms")
FLAGS = (
    "complete",
    "multiple_turns",
    "exact_words",
    "previewed",
    "wrong_preview",
    "accepted",
    "correct_final",
    "wrong_label",
    "abstained",
    "suggested",
    "correct_suggestion",
    "wrong_suggestion",
)
GROUPS = {
    "positive": {"simple": 4, "alternate": 4, "repair": 4},
    "control": {"ambiguous": 3, "negation": 3, "nearby": 2, "absent": 2, "action": 2},
}
TRANSFER_GROUPS = {
    "positive": {"simple": 3, "alternate": 2, "repair": 3},
    "control": {"ambiguous": 2, "negation": 2, "nearby": 2, "absent": 1, "action": 1},
}


def _counts(rows):
    timing = [row["wall_ms"] for row in rows]
    return {
        "clips": len(rows),
        **{flag: sum(row[flag] for row in rows) for flag in FLAGS},
        "wall_p50_ms": round(median(timing)),
        "wall_max_ms": max(timing),
    }


def _check_row(row, case, frame_ms):
    fields(row, (*TRIAL_METADATA, *FLAGS, "wall_ms"), "holdout trial")
    require(type(row["case"]) is int and row["case"] == case, "unexpected holdout case")
    require(
        all(type(row[key]) is bool for key in (*FLAGS, "positive")),
        "nonboolean holdout trial flag",
    )
    require(
        row["speaker"] in ("slt", "awb", "rms")
        and row["room"] in ("quiet", "fan", "room"),
        "unexpected holdout acoustics",
    )
    require(
        count(row["clip_ms"])
        and row["clip_ms"] > 0
        and row["clip_ms"] % frame_ms == 0
        and count(row["wall_ms"]),
        "invalid holdout timing",
    )
    require(not (row["complete"] and row["multiple_turns"]), "conflicting turn flags")
    require(not row["wrong_preview"] or row["previewed"], "missing preview")
    require(not row["wrong_label"] or row["accepted"], "missing final")
    require(not row["wrong_suggestion"] or row["suggested"], "missing suggestion")
    require(
        row["abstained"]
        == (row["complete"] and not row["accepted"] and not row["suggested"]),
        "conflicting abstention flags",
    )
    require(
        not row["correct_final"]
        or (
            row["positive"]
            and row["complete"]
            and row["accepted"]
            and not row["wrong_label"]
        ),
        "conflicting correct final flags",
    )
    require(
        not row["correct_suggestion"]
        or (row["positive"] and row["suggested"] and not row["wrong_suggestion"]),
        "conflicting correct suggestion flags",
    )
    if not row["positive"]:
        require(
            row["previewed"] == row["wrong_preview"]
            and row["accepted"] == row["wrong_label"]
            and row["suggested"] == row["wrong_suggestion"],
            "target appeared on a control without an error flag",
        )


def holdout(data, *, groups=GROUPS):
    fields(
        data,
        ("synthetic", "paced", "sample_rate", "frame_ms", *HASHES, "summary", "trials"),
        "holdout receipt",
    )
    require(
        data["synthetic"] is True
        and data["paced"] is False
        and type(data["sample_rate"]) is int
        and data["sample_rate"] == 24_000
        and type(data["frame_ms"]) is int
        and data["frame_ms"] == 50,
        "unexpected holdout replay configuration",
    )
    require(
        all(
            isinstance(data[key], str) and re.fullmatch(r"[0-9a-f]{64}", data[key])
            for key in HASHES
        ),
        "invalid holdout SHA-256",
    )
    rows = data["trials"]
    expected_clips = sum(sum(coverage.values()) for coverage in groups.values())
    require(
        isinstance(rows, list) and len(rows) == expected_clips, "missing holdout clips"
    )
    by_group = {"positive": [], "control": []}
    for case, row in enumerate(rows, 1):
        _check_row(row, case, data["frame_ms"])
        group = "positive" if row["positive"] else "control"
        require(row["group"] in tuple(groups[group]), "unexpected holdout group")
        by_group[group].append(row)
    for group, coverage in groups.items():
        subset = by_group[group]
        require(
            Counter(row["group"] for row in subset) == coverage,
            "missing holdout coverage",
        )
        require(
            len({row["speaker"] for row in subset}) >= 2
            and len({row["room"] for row in subset}) >= 2,
            "missing holdout acoustic coverage",
        )

    totals = {group: _counts(subset) for group, subset in by_group.items()}
    totals["all"] = _counts(rows)
    fields(data["summary"], totals, "holdout summary")
    for group, measured in totals.items():
        reported = data["summary"][group]
        fields(reported, measured, "holdout totals")
        require(
            all(count(value) for value in reported.values()) and reported == measured,
            "holdout summary differs from trial flags or timings",
        )

    positive = totals["positive"]
    positive["missed"] = positive["clips"] - positive["correct_final"]
    return {"hashes": {key: data[key] for key in HASHES}, "summary": totals}


def audit(directory=EVIDENCE, suite="holdout"):
    result = {"validated": {}, "missing": [], "invalid": {}, "paired_hosts": []}
    paired_hashes = {}
    groups = TRANSFER_GROUPS if suite == "transfer" else GROUPS
    for host in HOSTS:
        receipts = {}
        for version in VERSIONS:
            name = f"{suite}-{version}-{host}.json"
            try:
                data = read_json((directory / name).read_text(encoding="utf-8-sig"))
                result["validated"][name] = holdout(data, groups=groups)
                receipts[version] = data
            except FileNotFoundError:
                result["missing"].append(name)
            except OSError:
                result["invalid"][name] = "could not read evidence file"
            except (ValueError, RecursionError) as exc:
                result["invalid"][name] = str(exc)
        if receipts.keys() != set(VERSIONS):
            continue

        old, new = (receipts[version] for version in VERSIONS)
        changed = [key for key in HASHES if old[key] != new[key]]
        if changed:
            result["invalid"][host] = "within-host hash mismatch for " + ", ".join(
                changed
            )
            continue
        if any(
            old_row[key] != new_row[key]
            for old_row, new_row in zip(old["trials"], new["trials"], strict=True)
            for key in TRIAL_METADATA
        ):
            result["invalid"][host] = "within-host trial metadata differs"
            continue

        paired_hashes[host] = {key: old[key] for key in HASHES}
        result["paired_hosts"].append(host)
    if paired_hashes.keys() == set(HOSTS):
        linux, windows = (paired_hashes[host] for host in HOSTS)
        result["cross_host_hashes_match"] = {
            key: linux[key] == windows[key] for key in HASHES
        }
    result["ok"] = not result["missing"] and not result["invalid"]
    return result


JOURNAL_FLAGS = (
    "synthetic",
    "app_mic_denied",
    "escape_during_preview",
    "changed_then_restored_blocked",
    "stale_approval_blocked",
    "corrected_preview",
    "outline_aligned",
    "tracks_stopped",
    "keyboard_approval",
    "direct_proposal",
    "cue_after_audio",
    "permission_focus_return",
    "listening_blur_stopped",
    "permission_denial_blocked",
    "track_loss_blocked",
    "toolbar_verified",
)


def journal(data):
    fields(
        data,
        (
            *JOURNAL_FLAGS,
            "browser_version",
            "clicks_before_approval",
            "clicks_after_approval",
        ),
        "journal",
    )
    require(all(data[k] is True for k in JOURNAL_FLAGS), "missing voice review check")
    require(
        isinstance(data["browser_version"], str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){3}", data["browser_version"]),
        "invalid browser version",
    )
    for name, expected in (("clicks_before_approval", 0), ("clicks_after_approval", 1)):
        require(count(data[name]) and data[name] == expected, "incorrect click count")
    return data


def vale(data):
    flags = (
        "synthetic",
        "ambiguous_notes_excluded",
        "tracks_stopped",
        "unchanged_before_run",
        "only_coral_pinned",
        "files_untouched",
    )
    counts = {"setup_clicks": 2, "approved_clicks": 1, "downloads": 0}
    fields(data, (*flags, *counts, "browser_version"), "Vale")
    require(all(data[k] is True for k in flags), "missing Vale check")
    require(
        all(count(data[k]) and data[k] == v for k, v in counts.items()),
        "incorrect Vale counts",
    )
    require(
        isinstance(data["browser_version"], str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){3}", data["browser_version"]),
        "invalid browser version",
    )
    return data


def attended(data, attempt, *, direct=True):
    common = (
        "synthetic",
        "started",
        "listening",
        "reviewed",
        "matched",
        "approved",
        "verified",
    )
    setup = (
        "stopped",
        "expired",
        "waiting_permission",
        "permission_denied",
        "audio_opened",
    )
    reasons = ("focus_changed", "capture_failed", "request_expired")
    flags = common + (setup if attempt >= 2 else ()) + (reasons if attempt >= 3 else ())
    if attempt == 4:
        flags += (
            "direct_cue",
            "speech",
            "preview",
            "suggest",
            "final",
            "end",
            "error",
            "gap",
        )
    timed = "listen_to_review_ms" in data
    fields(data, flags + (("listen_to_review_ms",) if timed else ()), "attended")
    require(
        all(type(data[k]) is bool for k in flags) and not data["synthetic"],
        "invalid attended flags",
    )
    for later, earlier in zip(common[2:], common[1:-1], strict=True):
        require(not data[later] or data[earlier], "impossible approval sequence")
    if attempt == 4:
        require(data["direct_cue"] is direct, "incorrect practice cue")
        require(
            not data["reviewed"]
            or (
                data["speech"]
                and data["final"]
                and data["end"]
                and not data["error"]
                and not data["gap"]
            ),
            "unconfirmed review",
        )
    if attempt >= 2:
        require(not data["listening"] or data["audio_opened"], "missing device")
    require(
        timed == data["reviewed"] and (not timed or count(data["listen_to_review_ms"])),
        "invalid review time",
    )
    return data


def all_results(directory):
    result = {suite: audit(directory, suite) for suite in ("holdout", "unseen")}
    result["ok"] = all(section["ok"] for section in result.values())
    result["errors"] = {}
    for attempt, name in enumerate(("first", "second", "third", "direct"), 1):
        filename = f"attended-{name}-windows.json"
        try:
            result[filename] = attended(
                read_json((directory / filename).read_text(encoding="utf-8-sig")),
                attempt,
            )
        except (OSError, ValueError, RecursionError):
            result["ok"] = False
            result["errors"][filename] = "missing or invalid"
    for host in HOSTS:
        for kind, check in (
            ("journal", journal),
            ("confirmed", confirmed),
            ("vale", vale),
        ):
            filename = f"{kind}-{host}.json"
            try:
                result[filename] = check(
                    read_json((directory / filename).read_text(encoding="utf-8-sig"))
                )
            except (OSError, ValueError, RecursionError):
                result["ok"] = False
                result["errors"][filename] = "missing or invalid"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=EVIDENCE)
    result = all_results(parser.parse_args().evidence_dir)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
