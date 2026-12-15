import unittest

from .gate import decode
from .model_stream import Decoder


class DecoderTest(unittest.TestCase):
    def test_split_and_coalesced_frames(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(["chunk", 10, '{"click_'], "A"), [])
        ready = decoder.feed(
            ["chunk", 15, 'label":"Notes"}\n{"click_label":"Quartz"}\n'], "A"
        )
        commands = [decode(raw) for _, raw in ready]
        self.assertEqual(
            [(c.seq, c.session, c.label) for c in commands],
            [(0, "A", "Notes"), (1, "A", "Quartz")],
        )
        self.assertEqual([stamp for stamp, _ in ready], [15, 15])

    def test_rejects_truncation_duplicate_field_and_oversize_line(self):
        for packets in (
            [["chunk", 1, '{"click_label":'], ["eos", 2, ""]],
            [["chunk", 1, '{"click_label":"Notes","click_label":"Pin"}\n']],
            [["chunk", 1, "X" * 90], ["chunk", 2, "X" * 10]],
        ):
            with self.subTest(packets=packets), self.assertRaises(ValueError):
                decoder = Decoder()
                for packet in packets:
                    decoder.feed(packet, "A")
