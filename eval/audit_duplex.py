"""Audit saved duplex receipts using the standard library, without opening devices."""

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.matched.__main__ import REPORT_SCHEMA, summarize, verify_probe
from eval.matched.score import SCENARIOS, score
from streaming.check import replay
from streaming.model_stream import validate as replay_model


def require(condition, message):
    if not condition:
        raise ValueError(message)


def duration(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def matched(data, host, repeats, headed):
    require(
        data["host"] == host
        and data["schema"] == REPORT_SCHEMA
        and data["mode"] == "automated-fixture-and-glide-adapter-verification",
        "matched report identity",
    )
    require(
        data["headless"] is (not headed) and data["passed"] is True,
        "matched mode or status",
    )
    rows, probes = data["adapter_trials"], data["fixture_checks"]
    require(
        [(r["receipt"]["seed"], r["receipt"]["scenario"]) for r in rows]
        == [(seed, scene) for seed in range(1, repeats + 1) for scene in SCENARIOS],
        "matched case coverage",
    )
    require(
        [p["case"] for p in probes]
        == ["early", "outside", "missed", "after-stop", "untrusted", "double"],
        "fixture probe coverage",
    )
    for row in rows + probes:
        receipt = row["receipt"]
        require(
            receipt["platform"] == host
            and receipt["browser"] == ("Edge" if host == "Windows" else "Chromium"),
            "matched trial host",
        )
        require(
            row["blocked_requests"] == 0 and row["score"] == score(receipt),
            "matched score differs from events",
        )
    for row in rows:
        expected = (
            "cancel-cue" if row["receipt"]["scenario"] == "cancel" else "submitted"
        )
        require(
            row["receipt"]["participant"] == "glide-motion-adapter"
            and row["receipt"]["assists"] == 0
            and row["score"]["passed"] is True
            and row["adapter"]["decision"] == expected
            and row["adapter"]["samples"] > 0,
            "adapter result",
        )
    for probe in probes:
        require(
            probe["receipt"]["participant"] == "fixture-probe"
            and probe["verified"] is True
            and verify_probe(probe["case"], probe),
            "probe result",
        )
    require(data["summary"] == summarize(rows), "summary differs from rescored trials")
    return {"adapter_trials": len(rows), "fixture_probes": len(probes)}


def stream(data, host, model=False, classifier=None):
    require(data["host"] == host, "stream host")
    if classifier is not None:
        require(data["gguf"] is classifier, "decision classifier mode")
    errors = replay_model(data) if model else replay(data)
    require(not errors, ", ".join(errors))
    rows = data["runs"][0]["frames"]
    first, end = rows[0]["at_us"]["verified"], rows[-1]["sent_us"]
    require(first < end, "first verified click did not precede end")
    if classifier:
        require(
            data["runs"][-1]["frames"][0]["model"] == "hold",
            "missing independent classifier veto",
        )
    return {
        "cases": len(data["runs"]),
        "first_verified_us": first,
        "end_emitted_us": end,
    }


def delivery(data, status):
    clicks = ["launch-notes", "note-coral"]
    if status == "delivered":
        clicks.append("pin-note")
    require(
        data == {"clicks": clicks, "final_outcome": status, "subsequent_actions": 0},
        "unexpected delivery",
    )


def takeover(data, host):
    require(
        data["platform"] == host
        and data["source"] == "synthetic activity timestamps"
        and data["native_reader_available"] is (host == "Windows")
        and data["verified"] is True
        and data["stale_denied"] is True,
        "takeover provenance or stale approval",
    )
    delivery(data["interrupted"], "stopped")
    delivery(data["fresh_review"], "delivered")


def attended(data, retry):
    expected = (
        [("pointer", "stopped")]
        if retry
        else [("pointer", "timeout"), ("space", "stopped"), ("shortcut", "stopped")]
    )
    require(
        data["source"] == "attended Windows session" and data["verified"] is retry,
        "attended trial status",
    )
    for record, (cue, status) in zip(data["trials"], expected, strict=True):
        require(
            record["cue"] == cue
            and record["observed"] is True
            and record["stop_received"] is True
            and record["passed"] is (status == "stopped")
            and duration(record["cue_to_stop_ms"]),
            "cue evidence",
        )
        delivery(record["delivery"], status)
    return {
        record["cue"]: record["delivery"]["final_outcome"] for record in data["trials"]
    }


def attended_voice(data):
    trials = data["trials"]
    require(
        data["complete"] is True and [r["trial"] for r in trials] == [1, 2, 3],
        "attended voice coverage",
    )
    for r, expected in zip(
        trials, ("near_match", "accepted", "near_match"), strict=True
    ):
        interrupted = expected == "accepted"
        require(
            r["outcome"] == expected
            and r["interrupted"] is interrupted
            and r["duck_requested"] is True
            and r["gaps"] == 0
            and 0 < r["signal_frames"] <= r["frames"]
            and r["echo_available"] is True,
            "attended voice receipt",
        )
        require(
            ("cue_to_receipt_ms" in r) is interrupted
            and (not interrupted or duration(r["cue_to_receipt_ms"])),
            "attended voice timing",
        )
    return {"accepted": sum(r["interrupted"] for r in trials), "attempts": len(trials)}


def session(data, host):
    fields = (
        "addressed_screen_question",
        "microphone_draft",
        "microphone_revision",
        "microphone_stop_during_synthesized_reply",
        "synthetic_speaker_callback",
        "changed_frame_revoked",
        "late_frame_result_discarded",
        "missing_frame_revoked",
        "gguf_spoken_draft_to_synthesized_response",
        "gguf_grounded_review_card",
    )
    require(
        data["platform"] == host
        and data["hardware"] is False
        and all(data[key] is True for key in fields),
        "synthetic duplex session",
    )
    require(
        data["pixel_ocr_frames"] == data["grounded_review_cards"] == 2
        and data["gguf_stream_text_events"] > 1,
        "session observations",
    )
    return {"hardware": False, "text_events": data["gguf_stream_text_events"]}


def web(data, host, headed=False, *, field=False):
    checks = {
        "four independently reviewed steps discover dynamically revealed controls",
        "ambiguous visible labels refused",
        "replaced target invalidates approval",
        "Escape and manual application input cancel review",
        "unchanged click result stops the sequence before the next field",
        (
            "credential fields, file selection, submission, links and sensitive buttons/options excluded"
            if field
            else "credential fields, file selection, submission and links excluded"
        ),
        "loopback document fetched once and copied offline",
    }
    if host == "Linux":
        checks.add(
            "filled Port in the installed third-party Xpra connection form offline"
        )
    if headed:
        checks.add("moving foreground focus to a second window cancels approval")
    require(
        data["passed"] is True
        and set(data["checks"]) == checks
        and len(data["checks"]) == len(checks)
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", data["browser_version"]),
        "web coverage or status",
    )
    return {"checks": len(checks)}


def launcher(data, host, *, field=False):
    panels = data["panels"]
    require(
        set(panels)
        == {"reviewed", "live", "observer", "workbench", "web", "conversation"},
        "six panel coverage",
    )
    require(
        "Microphone off." in data["setup"]
        and "Local planner model verified." in data["setup"],
        "launcher defaults",
    )
    for name in ("reviewed", "live"):
        require(
            panels[name]["audio_controls"] is True and "Glide" in panels[name]["title"],
            "Tk panel availability",
        )
    reader = panels["observer"]
    require(
        reader["platform"] == host
        and reader["source"] == "generated canvas video stream"
        and all(
            reader[k] is True
            for k in (
                "whole_display_refused",
                "stop_discards_late_reply",
                "unique_match",
            )
        ),
        "window reader controls",
    )
    editor = panels["workbench"]
    require(
        editor["verified"] is True
        and editor["held_button_released"] is True
        and editor["network_attempts"] == 0,
        "editor controls",
    )
    web(panels["web"], host, field=field)
    require(
        all(
            panels["conversation"][k] is True
            for k in (
                "passed",
                "synthetic_video",
                "monitor_rejected",
                "ocr_review",
                "changed_view_cleared",
                "escape_revoked",
            )
        ),
        "conversation checks",
    )
    return {"panels": len(panels)}


def expected_service():
    queued, started, cancelled = (
        {"event": name} for name in ("queued", "started", "cancelled")
    )

    def proposal(verb, target, index=1):
        return {
            "event": "proposal",
            "index": index,
            "action": {"verb": verb, "target": target},
        }

    return {
        "1": [
            queued,
            started,
            proposal("archive", "atlas"),
            proposal("pin", "fern", 2),
            {"event": "complete", "count": 2},
        ],
        "2": [
            queued,
            started,
            proposal("pin", "coral"),
            {
                "event": "clarify",
                "reason": "Conflicting, unsupported or uncertain request",
            },
        ],
        "3": [queued, started, proposal("pin", "quartz"), cancelled],
        "4": [queued, cancelled],
    }


def service(data):
    require(
        data["events"] == expected_service(),
        "service task order, proposals or terminal event",
    )
    require(
        duration(data["elapsed_seconds"])
        and duration(data["cancel_reply_ms"])
        and data["cancel_reply_ms"] <= 1000 * data["elapsed_seconds"],
        "service timing",
    )
    return {"tasks": 4, "cancel_reply_ms": data["cancel_reply_ms"]}


def service_log(rows):
    keys = {r["session"] for r in rows}
    require(
        len(keys) == 1 and re.fullmatch(r"[0-9a-f]{32}", keys.pop()),
        "service session identity",
    )
    grouped = {"1": [], "2": []}
    for r in rows:
        require(type(r["task"]) is int, "service task identity")
        grouped[str(r["task"])].append(
            {k: v for k, v in r.items() if k not in {"session", "task"}}
        )
    require(
        grouped == {k: v for k, v in expected_service().items() if k in grouped},
        "service event trace",
    )
    require(
        rows.index(next(r for r in rows if r["event"] == "complete"))
        < rows.index(
            next(r for r in rows if r["event"] == "started" and r["task"] == 2)
        ),
        "queue ordering",
    )


def voice_stream(data):
    before, after = data["before"], data["after"]
    for rec in (before, after):
        require(
            rec["gaps"] == 0 and rec["filtered_frames"] > 0, "voice capture continuity"
        )
    require(
        before["interrupted"] is False
        and before["noise_confirmed"] is False
        and before["receipt_ms"] is None
        and before["receipt_frame_decode_ms"] is None,
        "voice baseline",
    )
    require(
        after["interrupted"] is True
        and after["noise_confirmed"] is True
        and after["receipt_ms"] == 2300
        and duration(after["receipt_frame_decode_ms"]),
        "voice synthetic stop",
    )
    return {"input_to_stop_ms": after["receipt_ms"]}


# Recorded paired replay totals and input identities for each independent audio corpus.
VOICE = {
    "challenge": (
        "challenge",
        "e9f70f65348df98a7673c2285540d15b006e2771bed14082029459e8ab436bee",
        7,
        10,
        5,
        6,
        1,
    ),
    "cancel": (
        "cancel",
        "e63ecf03195678fffbacdf62b30e79767aee82907f3166988b1e2ba1f7cec459",
        12,
        48,
        7,
        7,
        0,
    ),
    "cancel-base": (
        "cancel",
        "e63ecf03195678fffbacdf62b30e79767aee82907f3166988b1e2ba1f7cec459",
        12,
        48,
        6,
        7,
        0,
    ),
    "holdout": (
        "holdout",
        "78bf818cefe999b34188a5454e1ef33a799396472a862c4d4ee36217e4cee2a1",
        8,
        42,
        1,
        1,
        0,
    ),
    "rooms": (
        "rooms",
        "723b9603ffcc8d951fe77f8fa849ac3ba38917159efb177ba95d6c5c75fb65b9",
        9,
        12,
        6,
        6,
        0,
    ),
    "holdout-win": (
        "holdout",
        "8025876eaefefb26cdf76028a3234c625665384e240650e3dbcb57d9666d959e",
        4,
        22,
        3,
        3,
        2,
    ),
    "cancel-win": (
        "cancel",
        "6635dcc745fdd4863e628f1e776997ecaccfeb2dc66bb6de1f2c0b13d7288b56",
        3,
        12,
        2,
        3,
        0,
    ),
}


def voice(data, key):
    suite, digest, commands, controls, before, after, false = VOICE[key]
    require(
        (data["suite"], data["pcm_sha256"], data["commands"], data["controls"])
        == (suite, digest, commands, controls),
        "voice corpus identity",
    )
    require(
        data["baseline"] == {"hits": before, "false": false}
        and data["current"] == {"hits": after, "false": false},
        "voice paired counts",
    )
    changed = data["changed"]
    require(
        len(changed) == after - before
        and all(
            r["intended"] is True
            and r["before"].startswith("--")
            and "@" in r["after"]
            and r["case"]
            for r in changed
        ),
        "voice paired deltas",
    )
    return {
        "hits": after,
        "commands": commands,
        "false_stops": false,
        "controls": controls,
    }


def windows_voice(rows):
    return [
        voice(row, key)
        for row, key in zip(
            rows, ("challenge", "holdout-win", "cancel-win"), strict=True
        )
    ]


def parse(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON field")
        return obj

    def invalid_constant(value):
        raise ValueError(f"invalid JSON number {value}")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid_constant)


def audit(directory):
    result = {"validated": {}, "missing": [], "invalid": {}}

    def check(name, validator, *args):
        path = directory / name
        if not path.is_file():
            result["missing"].append(name)
            return
        try:
            raw = path.read_text(encoding="utf-8-sig")
            data = (
                [parse(line) for line in raw.splitlines()]
                if name.endswith(".jsonl")
                else parse(raw)
            )
            result["validated"][name] = validator(data, *args) or "validated"
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            StopIteration,
            OSError,
        ) as exc:
            result["invalid"][name] = str(exc) or type(exc).__name__

    for suffix in ("linux", "windows"):
        host = suffix.title()
        check(
            f"matched-{suffix}.json",
            matched,
            host,
            3 if suffix == "linux" else 1,
            False,
        )
        check(f"session-{suffix}.json", session, host)
        check(f"launcher-{suffix}.json", launcher, host)
        check(f"takeover-{suffix}.json", takeover, host)
        check(f"web-{suffix}.json", web, host)
        check(f"service-check-{suffix}.json", service)
        check(f"service-{suffix}.jsonl", service_log)
        check(f"stream-{suffix}.json", stream, host, False, suffix == "windows")
        check(f"stream-model-{suffix}.json", stream, host, True)
    check("matched-windows-repeated.json", matched, "Windows", 3, False)
    check("matched-linux-headed.json", matched, "Linux", 1, True)
    check("web-headed-linux.json", web, "Linux", True)
    check("stream-linux-gguf.json", stream, "Linux", False, True)
    check("attended-windows.json", attended, False)
    check("pointer-windows.json", attended, True)
    check("voice-attended-windows.json", attended_voice)
    check("voice-stream.json", voice_stream)
    check("voice-stream-windows.json", voice_stream)
    check("voice-windows.json", windows_voice)
    for key in ("challenge", "cancel", "cancel-base", "holdout", "rooms"):
        check(f"voice-{key}.json", voice, key)
    result["ok"] = not result["missing"] and not result["invalid"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence/duplex")
    result = audit(parser.parse_args().evidence_dir)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
