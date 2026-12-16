"""Check transfer, slow-verifier and integration evidence without loading models."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import count, fields, read_json, require
from eval.audit_turns import MODEL_HASHES, _sha256, journal_check, paced
from eval.audit_voice_action import HOSTS, TRIAL_METADATA, audit, holdout, vale

EVIDENCE = ROOT / "evidence" / "transfer"


def _slow(data, hashes):
    fields(data, ("synthetic", "paced", *MODEL_HASHES, "trials"), "slow replay")
    require(data["synthetic"] is True and data["paced"] is False, "wrong mode")
    require(all(data[k] == hashes[k] for k in MODEL_HASHES), "different model")
    rows = data["trials"]
    require(isinstance(rows, list) and len(rows) == 3, "missing slow check")
    for kind, row in zip(("repair", "cancel", "stop"), rows, strict=True):
        keys = ("end_count", "ends_before_release", "final_count", "suggestions")
        fields(
            row,
            ("case", "pcm_sha256", "passed", "decode_ms_of_audio", *keys),
            "slow trial",
        )
        require(row["case"] == kind and _sha256(row["pcm_sha256"]), "wrong slow trial")
        require(all(count(row[k]) for k in keys), "invalid event counts")
        lengths = row["decode_ms_of_audio"]
        require(
            isinstance(lengths, list)
            and 1 <= len(lengths) <= 2
            and all(count(t) and 0 < t <= 20000 and t % 50 == 0 for t in lengths)
            and (len(lengths) == 1 or lengths[1] > lengths[0]),
            "invalid decode lengths",
        )
        require(row["ends_before_release"] <= row["end_count"] <= 1, "unexpected end")
        if kind == "repair":
            require(
                row["passed"] is True
                or (row["passed"] is False and not row["final_count"]),
                "unexpected repair",
            )
            if row["passed"]:
                require(
                    len(lengths) == 2 and not row["ends_before_release"],
                    "missing second decode",
                )
        else:
            require(
                row["passed"] is True and not row["final_count"], "control selected"
            )
        require(
            row["final_count"] == int(kind == "repair" and row["passed"])
            and not row["suggestions"],
            "unexpected proposal",
        )
        if kind == "stop":
            require(
                len(lengths) == 1 and row["end_count"] == row["ends_before_release"],
                "activity after stop",
            )
        else:
            require(row["end_count"] == 1, "expected end")
    require(
        rows[0]["pcm_sha256"] == rows[2]["pcm_sha256"] != rows[1]["pcm_sha256"],
        "wrong Stop input",
    )
    return [row["pcm_sha256"] for row in rows], rows[0]["passed"]


def report(directory=EVIDENCE):
    def read(path):
        return read_json(path.read_text(encoding="utf-8-sig"))

    transfer = audit(directory, suite="transfer")
    require(transfer["ok"], "invalid transfer results")
    result = {}
    for host in HOSTS:
        fresh = transfer["validated"][f"transfer-new-{host}.json"]
        hashes = fresh["hashes"]
        scores = {}
        for suite in ("holdout", "unseen", "challenge"):
            name = f"{suite}-new-{host}.json"
            old = read(directory.parent / "turns" / name)
            new = read(directory / name)
            a, b = holdout(old), holdout(new)
            require(
                a["hashes"] == b["hashes"]
                and all(b["hashes"][k] == hashes[k] for k in MODEL_HASHES),
                "inputs differ",
            )
            require(
                all(
                    x[k] == y[k]
                    for x, y in zip(old["trials"], new["trials"], strict=True)
                    for k in TRIAL_METADATA
                ),
                "metadata differs",
            )
            scores[suite] = [a["summary"]["all"], b["summary"]["all"]]
        scores["transfer"] = [
            transfer["validated"][f"transfer-{v}-{host}.json"]["summary"]["all"]
            for v in ("old", "new")
        ]
        old_pcm, before = _slow(read(directory / f"slow-old-{host}.json"), hashes)
        new_pcm, after = _slow(read(directory / f"slow-new-{host}.json"), hashes)
        require(old_pcm == new_pcm and after, "invalid slow replay pair")
        journal_check(read(directory / f"journal-{host}.json"))
        vale(read(directory / f"vale-{host}.json"))
        turns = paced(read(directory / f"paced-{host}.json"), prior=False)
        require(
            all(turns["hashes"][k] == hashes[k] for k in MODEL_HASHES),
            "paced model mismatch",
        )
        result[host] = {
            "scores": scores,
            "slow_repair": [before, after],
            "paced": turns["summary"]["all"],
        }
    return result


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
