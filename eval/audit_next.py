"""Recompute preview results and check recorded decisions without loading models."""

import hashlib
import json
from pathlib import Path

if __package__:
    from .audit_language import audit
else:
    from audit_language import audit

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "evidence" / "next"


def require(ok, label):
    if not ok:
        raise ValueError(f"Inconsistent preview evidence: {label}")


def read(name):
    return json.loads((REPORTS / name).read_bytes())


def check_suite(host, suite, dataset, cases, actions):
    prompts = (ROOT / "eval" / dataset).read_bytes()
    report = read(f"{suite}-{host}.json")
    result = audit(json.loads(prompts), report)
    totals = result["overall"]
    require(
        report["inputs_sha256"] == hashlib.sha256(prompts).hexdigest()
        and result["ok"]
        and result["platform"].lower() == host
        and totals["cases"] == totals["exact_plans"] == cases
        and totals["expected_actions"] == totals["verified_actions"] == actions,
        f"{host} {suite}",
    )


def check_crops(host):
    for variant in ("", "-cached"):
        lines = (REPORTS / f"vlm{variant}-{host}.txt").read_text().splitlines()
        rows = [json.loads(line) for line in lines[:-1]]
        require(
            [row["outcome"] for row in rows]
            == [
                "stale inference",
                "label mismatch",
                "review declined",
                "stale review",
                "delivered",
            ]
            and [row["clicks"] for row in rows] == [[], [], [], [], ["Staff"]]
            and [row["discarded"] for row in rows] == [1, 0, 0, 1, 0]
            and lines[-1].startswith("PASS: Stop interrupted"),
            f"{host} crop outcomes",
        )
        for index, row in enumerate(rows):
            cached = bool(variant) and index >= 3
            require(
                row.get("cached", False) is cached
                and (cached or row["captured_during_inference"] > 0),
                f"{host} crop sampling",
            )


def check_speech(host):
    echo = (REPORTS / f"echo-{host}.txt").read_text()
    require(echo.count("raw 6   filtered 0") == 2, "echo recovery")
    controls = [row for row in echo.splitlines() if row.startswith("False Stops in 12")]
    require(
        len(controls) == 2 and all(row.endswith("filtered 0") for row in controls),
        "echo controls",
    )
    for variant, misses in (("-primary", 3), ("", 2), ("-sensitive", 1)):
        lines = (REPORTS / f"challenge{variant}-{host}.txt").read_text().splitlines()
        trials = [line.split() for line in lines[1:18]]
        require(
            len(trials) == 17
            and sum(t[1] == "Stop" for t in trials) == 7
            and sum(t[1] == "Stop" and t[3].startswith("--") for t in trials) == misses
            and [t[0] for t in trials if t[1] == "Ignore" and not t[3].startswith("--")]
            == ["quiet-nearby-pause-625"]
            and lines[-1].endswith(
                "4cf46c50c5d28ed1bb1c63b0e13d1d8c7a0815f3b6d334501239b2bb691f0965"
            ),
            f"{host} Stop {variant}",
        )
    for variant in ("", "-sensitive"):
        lines = (REPORTS / f"cancel{variant}-{host}.txt").read_text().splitlines()
        rows = [line.split() for line in lines[:-2]]
        commands = [
            row
            for row in rows
            if row[1:3] == ["glide", "cancel"] and row[3].startswith("-")
        ]
        counts = (
            len(commands),
            sum("@" in row[-1] for row in commands),
            sum("@" in row[-1] for row in rows if row not in commands),
        )
        expected = (
            ((12, 11, 6) if variant else (12, 7, 0))
            if host == "linux"
            else ((3, 3, 1) if variant else (3, 2, 0))
        )
        require(counts == expected, f"{host} Cancel {variant}")


def check_host(host):
    check_suite(host, "probes", "preview_requests.json", 18, 17)
    check_crops(host)
    check_speech(host)
    pdf = read(f"pdf-{host}.json")
    require(
        pdf["before_approval_files"] == 0
        and pdf["artifact"] == "document.pdf"
        and pdf["text"] == "Glide PDF verified: résumé & <plain text>.",
        f"{host} PDF",
    )
    live = read(f"live-{host}.json")
    require(
        live["system"].lower() == host
        and live["changed_during_review"]
        and live["stop_before_delivery"]
        and len(live["runs"]) == 4
        and all(
            row["verified"] and row["reason"] == "observed" for row in live["runs"]
        ),
        f"{host} live",
    )
    rows = read(f"scroll-{host}.json")
    require(
        len(rows) == 7
        and all(row["passed"] and row["opened"] == row["expected"] for row in rows)
        and [row["case"] for row in rows if row["reason"] == "ambiguous control"]
        == ["same-view duplicate", "separated duplicate"],
        f"{host} directory",
    )
    require(
        read(f"sdk-{host}.json")
        == {
            "status": "review_required",
            "actions": [
                {"verb": "archive", "target": "atlas"},
                {"verb": "pin", "target": "fern"},
            ],
        },
        f"{host} SDK",
    )


def main():
    for host in ("linux", "windows"):
        check_host(host)
        check_suite(host, "regression", "qualification.json", 96, 73)
        reader = read(f"reader-{host}.json")
        require(
            reader["reads"]
            == [
                "AI read “Staff”. Matches “Staff”.",
                "AI read “Staff”. Expected “Equipment”.",
            ]
            and all(
                reader[k] is True
                for k in (
                    "crop_only",
                    "voice_stop_checked",
                    "repeat_read_cached",
                    "navigation_discarded",
                    "stop_and_close_reaped_children",
                    "one_use_replay",
                )
            ),
            f"{host} reader",
        )
        chooser = read(f"chooser-{host}.json")
        require(
            chooser["artifacts_created"] == 0
            and chooser["stale_plan_discarded"]
            and chooser["stop_discarded_late_result"]
            and chooser["credential_header_absent"],
            f"{host} chooser",
        )
    streams = read("interchange-windows.json")
    require(
        streams == json.loads((ROOT / "providers" / "interchange.json").read_bytes())
        and streams["passed"] == streams["total"] == len(streams["trials"]) == 21
        and [m["alias"] for m in streams["loaded_models"]]
        == ["qwen-1.5b", "qwen-0.5b", "qwen-1.5b"]
        and all(r["passed"] for r in streams["trials"])
        and len(streams["json_probes"]) == 2
        and all(
            r["passed"] and r["streams"][0]["text_deltas"] > 1
            for r in streams["json_probes"]
        ),
        "model interchange",
    )
    rows = read("supervisor-windows.json")
    require(
        [row["receipt"] for row in rows] == ["Quartz:1", "Cobalt:1"]
        and all(
            row["passed"]
            and row["uia_dispatches"] == 3
            and row["fixture_file_and_uia_readback"]
            and row["foreground_and_cursor_samples_equal"]
            and row["rejections"]
            == ["WrongWindow", "StaleControl", "Revoked", "StaleObservation"]
            for row in rows
        ),
        "native supervisor",
    )
    print(
        "Preview receipts agree, including the recorded voice misses and false Stops."
    )


if __name__ == "__main__":
    main()
