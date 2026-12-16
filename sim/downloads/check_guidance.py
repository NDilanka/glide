"""Score file highlighting and reference interpretation without any file access."""

import argparse
import hashlib
import json
from pathlib import Path

from .guidance import interpret
from .supervisor import Artifact

CASES = Path(__file__).with_name("reference_cases.json")
DIGEST = "c48f94c53f73d318f86236c59ea7a619e715163c698a6eb1127db4d6979d9f66"
TRANSFER = "947d992537bcd66dcd0c80543171caa5bd01d6e81813f6a39275fcf0e0e3a9e6"


def check(*, transfer=False):
    path, digest = (CASES.with_name("reference_transfer.json"), TRANSFER) if transfer else (CASES, DIGEST)
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("The generated file guidance fixture changed.")
    fixture = json.loads(raw)
    layouts = {
        name: tuple(Artifact(**r, sha256="a" * 64, size=5) for r in layout["rows"])
        for name, layout in fixture["layouts"].items()
    }
    counts = {intent: 0 for intent in ("highlight", "review", "none")}
    errors = []
    for case in fixture["cases"]:
        reference = case["reference"]
        prior = None
        if reference and not reference["revoked"]:
            prior = next(r for r in layouts[reference["layout"]] if r.key == reference["key"])
        intent, target = interpret(case["text"], layouts[case["layout"]], prior)
        observed = {"intent": intent, "key": target.key if target else None}
        if observed == case["expected"]:
            counts[intent] += 1
        else:
            errors.append({"case": case["id"], "observed": observed})
    return {
        "synthetic": True,
        "typed_only": True,
        "fixture_sha256": digest,
        "trials": len(fixture["cases"]),
        "correct": counts,
        "errors": errors,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transfer", action="store_true")
    result = check(transfer=parser.parse_args().transfer)
    print(json.dumps(result, indent=2))
    raise SystemExit(1 if result["errors"] else 0)
