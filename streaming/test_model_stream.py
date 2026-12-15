import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from .gate import decode
from .model_stream import GOAL_TRIALS, Decoder, main, requested_note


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


class GoalTest(unittest.TestCase):
    def test_recognizes_single_note_goals(self):
        for case, note in (
            ("complete-fern", "Fern"),
            ("complete-quartz", "Quartz"),
            ("wrong-label", "Coral"),
            ("cancel", "Coral"),
        ):
            with self.subTest(case=case):
                self.assertEqual(requested_note(GOAL_TRIALS[case].prompt), note)
        self.assertEqual(requested_note('Please pin the note named “Fern”.'), "Fern")

    def test_cli_rejects_unsafe_or_mismatched_goals_before_launch(self):
        for request, reason in (
            ("Could you help with Fern?", "Ask to pin one named note"),
            ("How do I pin Fern?", "Ask to pin one named note"),
            ("Please don't pin Fern", "Ask to pin one named note"),
            ("Pin Fern and Quartz", "Ask to pin one named note"),
            ("Pin Fern and Maple", "Ask to pin one named note"),
            ("Pin Maple", "Ask to pin one named note"),
            ("Pin Coral", "The requested note and --approve-note must match"),
        ):
            argv = ["model_stream", "--verify", "--request", request, "--approve-note", "Fern"]
            with (
                self.subTest(request=request), patch("sys.argv", argv),
                redirect_stderr(StringIO()) as error,
            ):
                with self.assertRaises(SystemExit) as rejected:
                    main()
                self.assertEqual(rejected.exception.code, 2)
                self.assertIn(reason, error.getvalue())
