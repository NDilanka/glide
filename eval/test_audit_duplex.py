import json
import tempfile
import unittest
from pathlib import Path

from eval import audit_duplex as audit


class AuditDuplexTest(unittest.TestCase):
    def read(self, name):
        return json.loads((audit.ROOT / "evidence/duplex" / name).read_bytes())

    def test_matched_rejects_summary_and_raw_event_changes(self):
        for target in ("summary", "events"):
            record = self.read("matched-linux.json")
            if target == "summary":
                record["summary"][0]["visible_to_selection_ms"]["p95"] += 1
            else:
                record["adapter_trials"][0]["receipt"]["events"][0]["trusted"] = False
            with self.subTest(target=target), self.assertRaises(ValueError):
                audit.matched(record, "Linux", 3, False)

    def test_attended_timeout_and_voice_misses_are_preserved(self):
        pointer = self.read("attended-windows.json")
        self.assertEqual(audit.attended(pointer, False)["pointer"], "timeout")
        pointer["trials"][0]["passed"] = True
        with self.assertRaises(ValueError):
            audit.attended(pointer, False)
        voice = self.read("voice-attended-windows.json")
        self.assertEqual(audit.attended_voice(voice), {"accepted": 1, "attempts": 3})
        voice["trials"][0]["interrupted"] = True
        with self.assertRaises(ValueError):
            audit.attended_voice(voice)

    def test_missing_and_invalid_are_independently_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "service-check-linux.json").write_text(
                '{"events": {}, "events": {}}'
            )
            (root / "takeover-linux.json").write_text(
                json.dumps(self.read("takeover-linux.json"))
            )
            result = audit.audit(root)
            self.assertFalse(result["ok"])
            self.assertIn("stream-windows.json", result["missing"])
            self.assertEqual(
                result["invalid"], {"service-check-linux.json": "duplicate JSON field"}
            )
            self.assertEqual(list(result["validated"]), ["takeover-linux.json"])

    def test_late_service_proposal_is_detected(self):
        data = self.read("service-check-linux.json")
        data["events"]["3"].append(data["events"]["1"][2])
        with self.assertRaises(ValueError):
            audit.service(data)
