"""Validate the four synthetic download receipts without opening a browser."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import count, fields, read_json, require

EVIDENCE = ROOT / "evidence" / "review"
HOSTS = ("linux", "windows")
TYPED_CHECKS = (
    "synthetic",
    "independent_bytes_checked",
    "correct_destination_only",
    "sentinels_intact",
    "untrusted_approval_refused",
    "live_reorder",
    "stale_save_press_blocked",
    "held_stop_prevented_dispatch",
    "keyboard_save",
    "expiry_refused",
    "same_name_replacement",
    "existing_file_preserved",
)
TYPED_COUNTS = {
    "files_published": 1,
    "delayed_dropped": 2,
    "abstentions": 5,
    "cancellations_after_delivery": 8,
    "invalidated_selections": 6,
}
VOICE_CHECKS = (
    "synthetic",
    "manual_veto",
    "automatic_correction",
    "queue_reordered",
    "approved_transfer_superseded",
    "saved_bytes_verified",
    "capture_closed",
)
VOICE_COUNTS = {"files_before_corrected_save": 0, "files_saved": 1}

# Reference bytes for the one publication in each exercise. The existing
# receipts attest to byte checks without carrying the observed file digest.
TYPED_PAYLOAD = (
    "weather.txt",
    b"Weather\n\nClear mornings through Friday. Rain after 18:00 on Saturday.\n",
)
VOICE_PAYLOAD = (
    "calendar.txt",
    b"Calendar\n\nWednesday team review. Thursday walkthrough. Friday handoff.\n",
)


def _validate(data, checks, counts, payload, *additional_fields):
    carries_hash = isinstance(data, dict) and "payload_sha256" in data
    hash_field = ("payload_sha256",) if carries_hash else ()
    fields(
        data, (*checks, *counts, *additional_fields, *hash_field), "download receipt"
    )
    for key in checks:
        require(data[key] is True, f"download check did not pass: {key}")
    for key, expected in counts.items():
        require(count(data[key]) and data[key] == expected, f"unexpected count: {key}")
    filename, body = payload
    digest = hashlib.sha256(body).hexdigest()
    if carries_hash:
        require(data["payload_sha256"] == digest, "unexpected saved payload SHA-256")
    return {
        **data,
        "expected_payload": {
            "filename": filename,
            "bytes": len(body),
            "sha256": digest,
        },
        "payload_hash_in_receipt": carries_hash,
    }


def typed(data):
    result = _validate(
        data,
        TYPED_CHECKS,
        TYPED_COUNTS,
        TYPED_PAYLOAD,
        "browser_version",
        "actual_browser_downloads",
    )
    require(
        isinstance(data["browser_version"], str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){3}", data["browser_version"]),
        "invalid browser version",
    )
    delivery = {
        "published": data["files_published"],
        "discarded_as_stale": data["delayed_dropped"],
        "cancelled_after_delivery": data["cancellations_after_delivery"],
        "refused_existing_file": 1,
    }
    require(
        count(data["actual_browser_downloads"])
        and data["actual_browser_downloads"] == sum(delivery.values()),
        "browser downloads do not reconcile with delivery outcomes",
    )
    return {**result, "delivery_accounting": delivery}


def voice(data):
    return _validate(data, VOICE_CHECKS, VOICE_COUNTS, VOICE_PAYLOAD)


def document(data, *, portable):
    """Validate the independent readback and refusal checks of the Travel DOCX."""
    flags = (
        "synthetic",
        "heading_and_body_read_back",
        "reference_without_source_refused",
        "source_replacement_refused",
        "untrusted_approval_refused",
        "late_stop_prevented_publication",
        "held_stop_prevented_publication",
        "changed_review_refused",
        "existing_document_preserved",
        "same_folder_only",
        "typed_followup",
        "reference_consumed",
        "keyboard_approval",
    )
    counts = {"browser_deliveries": 3, "saved_samples": 3, "published_documents": 1}
    fields(
        data,
        (
            *flags,
            *counts,
            "browser_version",
            "writer_invoked",
            "portable_docx",
            "output_bytes",
            "payload_sha256",
        ),
        "document receipt",
    )
    require(all(data[key] is True for key in flags), "document check did not pass")
    require(
        all(count(data[k]) and data[k] == v for k, v in counts.items()),
        "incorrect document count",
    )
    require(
        data["writer_invoked"] is (not portable) and data["portable_docx"] is portable,
        "unexpected document renderer",
    )
    require(
        isinstance(data["browser_version"], str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){3}", data["browser_version"]),
        "invalid browser version",
    )
    require(
        count(data["output_bytes"])
        and 0 < data["output_bytes"] <= 256 * 1024
        and isinstance(data["payload_sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", data["payload_sha256"]),
        "invalid document size or digest",
    )
    if portable:
        # The portable archive contains no variable timestamps or personal metadata.
        require(
            data["output_bytes"] == 2298
            and data["payload_sha256"]
            == "4f2e9acd72de33eb64176ba38ce82a920032200d7863b3806d2a53123ae1b118",
            "unexpected portable document bytes",
        )
    return data


def audit(directory=EVIDENCE):
    directory = Path(directory)
    validated, missing, invalid = {}, [], {}
    for host in HOSTS:
        for kind, check in (("downloads", typed), ("downloads-voice", voice)):
            name = f"{kind}-{host}.json"
            try:
                validated[name] = check(
                    read_json((directory / name).read_text(encoding="utf-8-sig"))
                )
            except FileNotFoundError:
                missing.append(name)
            except OSError:
                invalid[name] = "could not read receipt"
            except (ValueError, RecursionError) as exc:
                invalid[name] = str(exc)
    return {
        "ok": not (missing or invalid),
        "validated": validated,
        "missing": missing,
        "invalid": invalid,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=EVIDENCE)
    result = audit(parser.parse_args().directory)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
