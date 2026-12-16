"""Regression checks for the four generated download receipts."""

import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_downloads as downloads

WEATHER_SHA = "6f223a84d897ff5fd21cdf139378a568ea10a93d5bde85483a44aa29e1ceece5"
CALENDAR_SHA = "96797816989acbd8a3a1f9d6dc8fb21aa817abb5e50c51469308a48fef8307fe"


def _receipt(name):
    return json.loads((downloads.EVIDENCE / name).read_text(encoding="utf-8-sig"))


class DownloadAuditTests(unittest.TestCase):
    def test_document_renderer_content_and_stop_evidence(self):
        for name, portable in (("document", False), ("portable", True)):
            source = _receipt(f"{name}-linux.json")
            self.assertIs(downloads.document(source, portable=portable), source)
            for changes in (
                {"writer_invoked": portable},
                {"late_stop_prevented_publication": False},
                {"output_bytes": True},
                {"heading_and_body_read_back": False},
                {"payload_sha256": "/tmp/failure"},
                {"published_documents": True},
                {"source_file": "unwanted field"},
            ):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    downloads.document({**source, **changes}, portable=portable)
        with self.assertRaises(ValueError):
            downloads.document({**source, "payload_sha256": "0" * 64}, portable=True)

    def test_existing_receipts_reconcile_and_match_reference_payloads(self):
        result = downloads.audit()
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["validated"]), 4)
        for host in downloads.HOSTS:
            typed = result["validated"][f"downloads-{host}.json"]
            voice = result["validated"][f"downloads-voice-{host}.json"]
            self.assertEqual(sum(typed["delivery_accounting"].values()), 12)
            self.assertEqual(
                typed["expected_payload"],
                {"filename": "weather.txt", "bytes": 70, "sha256": WEATHER_SHA},
            )
            self.assertEqual(
                voice["expected_payload"],
                {"filename": "calendar.txt", "bytes": 71, "sha256": CALENDAR_SHA},
            )

    def test_safety_and_accounting_mutations_are_rejected(self):
        typed = _receipt("downloads-linux.json")
        voice = _receipt("downloads-voice-linux.json")
        for validate, source, changes, reason in (
            (downloads.typed, typed, {"actual_browser_downloads": 11}, "reconcile"),
            (downloads.typed, typed, {"files_published": True}, "unexpected count"),
            (
                downloads.typed,
                typed,
                {"held_stop_prevented_dispatch": False},
                "did not pass",
            ),
            (downloads.typed, typed, {"keyboard_save": 1}, "did not pass"),
            (downloads.typed, typed, {"browser_version": "1.2.3"}, "browser version"),
            (
                downloads.typed,
                typed,
                {"transcript": "extra field"},
                "unexpected download receipt",
            ),
            (downloads.voice, voice, {"capture_closed": False}, "did not pass"),
            (downloads.voice, voice, {"manual_veto": False}, "did not pass"),
            (
                downloads.voice,
                voice,
                {"files_before_corrected_save": 1},
                "unexpected count",
            ),
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, reason),
            ):
                validate({**source, **changes})

    def test_optional_observed_hash_must_match_the_right_file(self):
        for validate, name, correct, wrong in (
            (downloads.typed, "downloads-linux.json", WEATHER_SHA, CALENDAR_SHA),
            (downloads.voice, "downloads-voice-linux.json", CALENDAR_SHA, WEATHER_SHA),
        ):
            source = _receipt(name)
            source.pop("payload_sha256", None)
            self.assertFalse(validate(source)["payload_hash_in_receipt"])
            self.assertTrue(
                validate({**source, "payload_sha256": correct})[
                    "payload_hash_in_receipt"
                ]
            )
            for value in (wrong, "0" * 64, 0):
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaisesRegex(ValueError, "payload SHA-256"),
                ):
                    validate({**source, "payload_sha256": value})

    def test_missing_duplicate_and_nonfinite_receipts_fail_independently(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for name in (
                "downloads-linux.json",
                "downloads-voice-linux.json",
                "downloads-windows.json",
            ):
                shutil.copyfile(downloads.EVIDENCE / name, directory / name)
            (directory / "downloads-linux.json").write_text(
                '{"synthetic":true,"synthetic":true}', encoding="utf-8"
            )
            (directory / "downloads-voice-linux.json").write_text(
                '{"files_saved":NaN}', encoding="utf-8"
            )
            result = downloads.audit(directory)
        self.assertFalse(result["ok"])
        self.assertEqual(result["missing"], ["downloads-voice-windows.json"])
        self.assertEqual(set(result["validated"]), {"downloads-windows.json"})
        self.assertEqual(
            result["invalid"],
            {
                "downloads-linux.json": "duplicate JSON field",
                "downloads-voice-linux.json": "nonfinite JSON number",
            },
        )


if __name__ == "__main__":
    unittest.main()
