"""Review must survive the entire provider batch before approval is possible."""

import unittest
from unittest.mock import Mock

from duplex.steering import Steering
from duplex.stream_types import Update
from native.web_control.voice_review import SpokenReview


class RevocationTests(unittest.TestCase):
    def setUp(self):
        session = Mock()
        session.app.return_value = {
            "buttons": [
                {"label": "Menu", "ambiguous": False, "bounds": [10, 10, 40, 30]},
                {"label": "Hidden", "ambiguous": False, "bounds": [90, 300, 80, 30]},
            ]
        }
        session.page.evaluate.return_value = [True, False]
        voice = self.voice = SpokenReview(session, ())
        voice.stream.close()
        self.assertTrue(voice.stream.wait_closed())
        voice.stream = Mock()
        voice.start(1)
        session.page.evaluate.return_value = []
        voice._propose = Mock()

    def test_occluded_outer_controls_do_not_reach_provider(self):
        self.assertEqual(self.voice.stream.begin.call_args.args[0].labels, ("Menu",))

    def feed(self, *kinds):
        self.voice.stream.poll.return_value = [
            Update(kind, "Menu" if kind in ("preview", "final") else "", 1)
            for kind in kinds
        ]
        self.voice.tick(1)

    def test_revocations_in_same_batch(self):
        for later in ("speech", "preview", "clear", "error", "stopped"):
            with self.subTest(later=later), self.assertRaises(ValueError):
                self.feed("final", "end", later)
        with self.assertRaises(ValueError):
            self.feed("final", "clear", "end")
        self.voice._propose.assert_not_called()

    def test_revocation_between_poll_and_proposal(self):
        self.voice.stream.finish_if_current.return_value = False
        with self.assertRaises(ValueError):
            self.feed("final", "end")
        self.voice._propose.assert_not_called()

    def test_only_current_completed_final_can_propose(self):
        self.feed("preview", "clear", "final")
        self.voice._propose.assert_not_called()
        self.feed("end")
        self.voice.stream.finish_if_current.assert_called_once_with(1, "Menu")
        self.voice._propose.assert_called_once_with()
        self.voice.session.execute.assert_not_called()

    def test_claim_refuses_a_newer_batch(self):
        stream = Steering(lambda: None)
        self.addCleanup(stream.close)
        with stream._cv:
            stream._ready = True
            stream._revision = 1
            stream._target = "Menu"
            stream._events.append(Update("speech", revision=1))
        self.assertFalse(stream.finish_if_current(1, "Menu"))
        self.assertTrue(stream.ready)
