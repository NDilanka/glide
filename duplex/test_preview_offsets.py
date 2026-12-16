"""Packet alignment, provisional event timing, and coverage denominators."""

import unittest

from . import check_preview_offsets as check


class PreviewOffsetsTests(unittest.TestCase):
    def test_offsets_only_shift_the_same_pcm_and_pad_the_last_packet(self):
        clip = b"\x01\x02" * 1223
        self.assertEqual(list(check._OFFSETS), list(range(0, 50, 5)))
        for offset in check._OFFSETS:
            pcm = check._shifted(clip, offset)
            leading = offset * 48
            self.assertEqual(pcm[:leading], bytes(leading))
            self.assertEqual(pcm[leading : leading + len(clip)], clip)
            tail = pcm[leading + len(clip) :]
            self.assertEqual(tail, bytes(len(tail)))
            self.assertLess(len(tail), 2400)
            self.assertEqual(len(pcm) % 2400, 0)

    def test_durations_include_clears_and_replacements_on_packet_boundaries(self):
        previews = [(600, "A"), (650, ""), (750, "A"), (850, "B"), (1000, "")]
        agreement = [(350, "A"), (700, ""), (800, "B")]
        row = check._score(previews, agreement, "A", "B", 1050)
        self.assertTrue(row["dual_preview_in_order"])
        self.assertEqual(row["first_target_agreement_at_ms"], 350)
        self.assertEqual(row["first_target_agreement_duration_ms"], 350)
        self.assertEqual(row["first_target_preview_at_ms"], 600)
        self.assertEqual(row["first_target_visible_ms"], 150)
        self.assertEqual(row["final_target_visible_ms"], 150)
        self.assertFalse(row["wrong_preview"])
        same_packet = check._score([(100, "A"), (100, "B")], [], "A", "B", 150)
        self.assertEqual(same_packet["first_target_visible_ms"], 0)
        self.assertTrue(same_packet["dual_preview_in_order"])
        self.assertFalse(same_packet["first_target_after_final"])
        reversed_order = check._score(
            [(100, "B"), (150, "C"), (200, "A")], [], "A", "B", 250
        )
        self.assertFalse(reversed_order["dual_preview_in_order"])
        self.assertTrue(reversed_order["first_target_after_final"])
        self.assertTrue(reversed_order["wrong_preview"])

    def test_missing_initial_preview_and_unseen_agreement_remain_in_denominators(self):
        rows = []
        for case, first, previews in (
            ("correction", "A", [(100, "B")]),
            ("correction", "A", []),
            ("direct", None, [(100, "B"), (100, "")]),
        ):
            rows.append(
                {
                    "scene": "journal",
                    "case": case,
                    "endpoint_ms": 200,
                    "unexpected_decision": False,
                    **check._score(previews, [(50, "A")], first, "B", 200),
                }
            )
        self.assertIsNone(rows[0]["first_target_preview_at_ms"])
        self.assertEqual(rows[0]["first_target_visible_ms"], 0)
        self.assertTrue(rows[2]["final_target_preview"])
        self.assertEqual(rows[2]["final_target_visible_ms"], 0)
        correction, direct = check._summary(rows)[:2]
        self.assertEqual(correction["trials"], 2)
        self.assertEqual(correction["first_target_previews"], 0)
        self.assertEqual(correction["final_target_previews"], 1)
        self.assertEqual(correction["ordered_dual_previews"], 0)
        self.assertIsNone(direct["ordered_dual_previews"])
