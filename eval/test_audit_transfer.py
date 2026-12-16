"""Slow speculative checks cannot pass by omitting a decision or retrying Stop."""

import unittest

from eval.audit_transfer import EVIDENCE, _slow, read_json, report


class TransferAudit(unittest.TestCase):
    def setUp(self):
        self.data = read_json((EVIDENCE / "slow-new-linux.json").read_text())
        self.rows = self.data["trials"]

    def test_paired_reports(self):
        result = report()
        for host in ("windows", "linux"):
            self.assertEqual(result[host]["slow_repair"], [False, True])

    def test_prefix_declared_complete(self):
        self.rows[0]["ends_before_release"] = 1
        with self.assertRaises(ValueError):
            _slow(self.data, self.data)

    def test_stop_followed_by_retry(self):
        self.rows[2]["decode_ms_of_audio"].append(6000)
        with self.assertRaises(ValueError):
            _slow(self.data, self.data)

    def test_stop_swapped_recording(self):
        self.rows[2]["pcm_sha256"] = "a" * 64
        with self.assertRaises(ValueError):
            _slow(self.data, self.data)

    def test_veto_suggested_a_target(self):
        self.rows[1]["suggestions"] = 1
        with self.assertRaises(ValueError):
            _slow(self.data, self.data)
