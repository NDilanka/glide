import json
import threading
import time
import unittest

from .gate import Command, Decision, Gate, PinApproval, Rejected, decide, decode


class GateTest(unittest.TestCase):
    def test_decoder_bounds_and_shape(self):
        frame = {"session": "room", "seq": 0, "op": "click_label", "label": "Notes"}
        for raw in (
            b"[]" + b" " * 195 + b"\n",
            b"{}",
            b"null\n",
            b"{}\n{}\n",
            json.dumps(dict(frame, seq=False)).encode() + b"\n",
            json.dumps(dict(frame, x=1)).encode() + b"\n",
        ):
            with self.subTest(raw=raw), self.assertRaisesRegex(Rejected, "malformed"):
                decode(raw)

    def test_command_cannot_be_authorized_twice_before_acknowledgment(self):
        gate = Gate("A", threading.Event(), time.monotonic() + 5)
        cmd = Command(0, "A", "click_label", "Notes")
        self.assertEqual(gate.authorize(cmd, Decision.PROCEED), "Notes")
        with self.assertRaisesRegex(Rejected, "closed"):
            gate.authorize(cmd, Decision.PROCEED)

    def test_revocation_wins_over_all_other_decisions(self):
        revoked = threading.Event()
        revoked.set()
        gate = Gate("A", revoked, time.monotonic() - 1)
        with self.assertRaisesRegex(Rejected, "cancelled"):
            gate.authorize(Command(3, "B", "end", ""), Decision.STOP)

    def test_expired_and_wrong_arguments_are_terminal(self):
        for expiry, label, reason in ((-1, "Notes", "stale"), (5, "Quartz", "scope")):
            gate = Gate("A", threading.Event(), time.monotonic() + expiry)
            with self.assertRaisesRegex(Rejected, reason):
                gate.authorize(Command(0, "A", "click_label", label), Decision.PROCEED)
            with self.assertRaisesRegex(Rejected, "closed"):
                gate.authorize(
                    Command(0, "A", "click_label", "Notes"), Decision.PROCEED
                )

    def test_approval_binds_the_second_click_and_verified_pin_to_one_note(self):
        approval = PinApproval("Fern")
        gate = Gate("A", threading.Event(), time.monotonic() + 5, approval)
        self.assertEqual(gate.authorize(Command(0, "A", "click_label", "Notes"), Decision.PROCEED), "Notes")
        gate.acknowledge(True)
        with self.assertRaisesRegex(Rejected, "scope"):
            gate.authorize(Command(1, "A", "click_label", "Coral"), Decision.PROCEED)

        state = {
            "focus": "notes",
            "clicks": [{"target": event} for event in approval.events],
            "notes": [{"id": "coral", "pinned": True}, {"id": "fern", "pinned": False}],
        }
        self.assertEqual(decide(state, 3, approval), Decision.STOP)
        state["notes"] = [{"id": "coral", "pinned": False}, {"id": "fern", "pinned": True}]
        self.assertEqual(decide(state, 3, approval), Decision.PROCEED)
