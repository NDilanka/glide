"""Validate the offline host-check receipts without running the checks again."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval import audit_preview_timing, check_review_host
from eval.audit_steering import read_json

EVIDENCE = ROOT / "evidence" / "review"
HOSTS = ("linux", "windows")
RECEIPT_NAMES = {"paired-review": "paired-guard"}


def audit(directory=EVIDENCE, *, host="both", group="all"):
    """Report receipt coverage and validity for the selected hosts and checks."""
    if host not in (*HOSTS, "both"):
        raise ValueError("Unknown host")
    hosts = HOSTS if host == "both" else (host,)
    steps = check_review_host.GROUPS[group]
    directory = Path(directory)
    results = {}
    for selected in hosts:
        missing, invalid = [], []
        for step in steps:
            stem = RECEIPT_NAMES.get(step.name, step.name)
            filename = f"{stem}-{selected}.json"
            path = directory / filename
            try:
                payload = path.read_bytes()
                if step.name == "preview":
                    audit_preview_timing.preview(
                        read_json(payload.decode("utf-8-sig")), selected
                    )
                else:
                    check_review_host._validate(step.name, payload)
            except FileNotFoundError:
                missing.append(filename)
            except Exception:  # noqa: BLE001 - validator errors can contain receipt text
                invalid.append(filename)
        results[selected] = {
            "expected": len(steps),
            "validated": len(steps) - len(missing) - len(invalid),
            "missing": missing,
            "invalid": invalid,
        }
    return {
        "ok": all(not (row["missing"] or row["invalid"]) for row in results.values()),
        "group": group,
        "hosts": results,
    }


def main(argv=None):
    parser = check_review_host._Arguments(description=__doc__)
    parser.add_argument("--host", choices=(*HOSTS, "both"), default="both")
    parser.add_argument(
        "--group", choices=tuple(check_review_host.GROUPS), default="all"
    )
    parser.add_argument("--directory", type=Path, default=EVIDENCE)
    try:
        args = parser.parse_args(argv)
    except ValueError:
        print('{"ok":false,"error":"invalid_arguments"}')
        return 2
    result = audit(args.directory, host=args.host, group=args.group)
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
