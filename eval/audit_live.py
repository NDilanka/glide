"""Check consistency of the packaged cross-platform experimental evidence."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "evidence" / "live"


def read(name):
    return json.loads((REPORTS / (name + ".json")).read_text(encoding="utf8"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def audit():
    synthetic = "".join(
        (REPORTS / name).read_text(encoding="utf8")
        for name in ("echo-linux.txt", "echo-stress-linux.txt")
    )
    require(
        synthetic == (REPORTS / "echo-windows.txt").read_text(encoding="utf8"),
        "Synthetic speech reports disagree across platforms",
    )
    voice = read("voice-windows")
    trials = voice["trials"]
    require(
        voice["complete"]
        and [row["trial"] for row in trials] == [1, 2, 3]
        and [row["interrupted"] for row in trials] == [True, False, True]
        and all(
            row["echo_available"]
            and row["filtered_frames"] > 0
            and row["interrupted"] == (row.get("cue_to_receipt_ms", 0) > 0)
            for row in trials
        ),
        "Attended speech results inconsistent or miss omitted",
    )
    runner = hashlib.sha256((ROOT / "live" / "transfer.py").read_bytes()).hexdigest()
    fixture = None
    for name in ("linux", "windows"):
        workflow = read(name)
        require(
            workflow["system"].lower() == name and len(workflow["runs"]) == 4,
            "Missing host or task",
        )
        require(
            workflow["stop_before_delivery"] and workflow["changed_during_review"],
            "Review failed",
        )
        for row in workflow["runs"]:
            require(
                row["verified"] and row["reason"] == "observed" and row["actions"],
                "Missing effect",
            )
            require(
                row["captures"] > row["changes"] >= len(row["actions"]),
                "Missing captures",
            )
        form = workflow["runs"][-1]
        require(
            form["discarded"]
            and form["while_planning"]
            and form["model_decisions"] >= 2,
            "Missing invalidation",
        )
        require(
            sum(r["ocr_checks"] for r in workflow["runs"]) == 10,
            "Incomplete OCR checks",
        )
        for mode, total in (("first", 2), ("branches", 3)):
            report = read(mode + "-" + name)
            require(
                report["system"].lower() == name
                and report["test_source_sha256"] == runner,
                "Transfer source changed",
            )
            fixture = fixture or report["fixture_sha256"]
            require(fixture == report["fixture_sha256"], "Different fixture")
            cases = report["cases"]
            require(
                len(cases) == 3
                and report["verified"] == total == sum(c["verified"] for c in cases),
                "Bad total",
            )
            require(
                not any(c["post_load_requests"] or c["error"] for c in cases),
                "Unexpected request or error",
            )
            require(
                cases[2]["ledger"] == {"audit": [], "booked": []}
                and not cases[2]["actions"],
                "Ambiguous effect",
            )
            require(cases[1]["ledger"]["booked"] == ["meridian"], "Wrong room")
            if mode == "branches":
                require(
                    cases[0]["shadow_branches"] > 0
                    and cases[0]["model_decisions"] >= 2
                    and cases[0]["ledger"]["audit"] == ["nav:programs", "inspect:moon"],
                    "Wrong branch",
                )
            else:
                require(
                    not cases[0]["verified"] and not cases[0]["ledger"]["audit"],
                    "First miss was lost",
                )
        providers = read("loopback-" + name)
        require(
            providers["local"] == providers["loopback_http"]
            and min(providers["streamed_chunks"]) > 1,
            "Provider mismatch",
        )
    for name, mode in (
        ("wpf", "invoke_effect_uia_readback"),
        ("winforms", "background_invoke_refused_before_dispatch"),
    ):
        row = read(name)
        require(
            row["fixture"] == name and row["passed"] and row[mode],
            "Unexpected background result",
        )
        require(
            all(
                row[k]
                for k in (
                    "foreground_samples_equal",
                    "cursor_samples_equal",
                    "fixture_activation_events_absent",
                    "same_title_other_process_unchanged",
                )
            ),
            "Background changed focus",
        )
    require(
        read("foreground")["set_value_uia_readback"]
        and read("takeover")["pending_invoke_rejected"] == "stopped",
        "Attended check missing",
    )


if __name__ == "__main__":
    audit()
    print("Cross-platform live evidence consistent")
