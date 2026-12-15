"""Check the December field reports offline. Known misses are part of the record."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_duplex import launcher, require
from eval.check_freefall_interrupt import REVISION
from streaming.model_stream import validate


def read(name):
    return json.loads((ROOT / "evidence/field" / (name + ".json")).read_bytes())


def interruptions():
    probe = read("freefall-probe")
    require(probe["revision"] == REVISION, "Freefall revision")
    for provider in ("openai", "gemini"):
        report = probe[provider]
        require(
            report["explicit_stop_calls"] == 1
            and report["cancel_tools_cancelled_pending"] is True
            and report["events"]
            == [
                {
                    "event": name,
                    "speaker_flush_flag": flag,
                    "pending_tool_cancelled": False,
                    "stop_calls": 0,
                }
                for name, flag in (("activity", False), ("interrupted", True))
            ],
            provider,
        )
    live = read("codeword-attended-windows")
    rows = live["trials"]
    require(
        live["protocol"] == "red-panda"
        and live["complete"] is False
        and [
            (t["trial"], t["outcome"], t["gaps"], t["codeword_candidate"]) for t in rows
        ]
        == [(1, "capture_gap", 8, False), (2, "unconfirmed_codeword", 0, True)]
        and all(
            t["duck_requested"] and not t["interrupted"] and not t["codeword_stop"]
            for t in rows
        ),
        "attended outcomes",
    )
    samples = [r for suite in read("codeword-windows") for r in suite["rows"]]
    hits = [r for r in samples if r["phrase"] == "red panda"]
    controls = [r for r in samples if r["phrase"] not in ("red panda", "glide stop")]
    require(
        len(hits) == 4
        and all(r["enabled"] for r in hits)
        and len(controls) == 28
        and all(r["enabled"] is None for r in controls),
        "SAPI results",
    )
    old, new, clean, control = read("capture-windows")
    require(
        all(
            t["rate"] == 44100 and t["stall_ms"] == 1200 and t["codeword_stop"]
            for t in (old, new)
        )
        and old["retain_invalid_queue"]
        and not new["retain_invalid_queue"]
        and [old["queue_full_gaps"], new["queue_full_gaps"]] == [4, 1]
        and new["frames"] - old["frames"] == 6
        and clean["codeword_stop"]
        and not control["stop"],
        "simulated queue recovery",
    )
    return {
        "physical_stops": 0,
        "physical_trials": len(rows),
        "synthetic_hits": len(hits),
    }


def host_checks(host):
    def local(name):
        return read(name + "-" + host.lower())

    y = local("yield")
    speech = [t for t in y["trials"] if t["human_track"]]
    controls = [t for t in y["trials"] if not t["human_track"]]
    require(
        y["platform"] == host
        and y["synthetic"]
        and y["decoder"] == "no words"
        and y["job_stops"] == y["default_silences"] == y["revoked_silences"] == 0
        and len(speech) == 15
        and all(t["yield_ms"] >= t["track_start_ms"] for t in speech)
        and len(controls) == 6
        and [t["case"] for t in controls if t["yield_ms"] is not None]
        == ["echo-moving"],
        "speaker yield",
    )
    notes = local("notes")
    require(
        notes["host"] == host
        and notes["mode"] == "field-notes"
        and not validate(notes),
        "Notes replay",
    )
    launch = local("launcher")
    summary = launcher(launch, host, field=True)
    web = local("web")
    require(
        web["passed"]
        and web["planner"].startswith("Pinned Qwen2.5")
        and web["checks"]
        == launch["panels"]["web"]["checks"]
        + [
            "live GGUF and browser: three unquoted proposals, review before each click, select and fill",
            "negated, ambiguous, absent target, unavailable option and compound instructions refused",
            "replacement of model-selected field invalidates the review",
            "app mutation and Stop during live model inference each prevented review from arming",
        ],
        "browser planner",
    )
    turn = local("realtime")
    require(
        turn["platform"] == host
        and turn["transport"] == "scripted loopback WebSocket"
        and turn["requests"] == 2
        and all(
            turn[k] is True
            for k in (
                "synthetic_video",
                "local_and_discard_offline",
                "stale_preview_cleared",
                "exact_payload",
                "streamed_text",
                "cancel_observed",
                "fresh_local_turn",
                "passed",
            )
        ),
        "loopback",
    )
    return dict(
        summary,
        notes=len(notes["runs"]),
        web_checks=len(web["checks"]),
        simulated_silences=len(speech),
        false_silences=1,
    )


if __name__ == "__main__":
    require(validate(read("notes-linux-first")), "preliminary failure missing")
    require(not validate(read("notes-linux-custom")), "custom Notes replay")
    result = {"voice": interruptions()}
    for host in ("Windows", "Linux"):
        result[host] = host_checks(host)
    print(json.dumps(result, indent=2))
