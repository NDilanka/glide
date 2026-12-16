"""A pending verification cannot override the next request or an interruption."""

import threading
import unittest

from .checked_stream import CheckedStream


class Verifier:
    def __init__(self):
        self.enter = threading.Event()
        self.go = threading.Event()
        self.output = ("Show Menu", "Menu")

    def verify(self, pcm, labels):
        self.enter.set()
        self.go.wait(2)
        return self.output


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.verify = Verifier()
        self.addCleanup(self.verify.go.set)
        self.s = CheckedStream(None, self.verify, consent=True)
        self.s._labels = ("Menu", "Toolbar")
        self.s._revision = 1
        self.addCleanup(self.s.close)

    def submit(self, free="show menu"):
        self.s._complete("show menu", free, "Menu")
        self.assertTrue(self.verify.enter.wait(1))
        self.assertFalse(any(e.kind == "final" for e in self.s.poll()))

    def finish(self):
        self.verify.go.set()
        self.s._job.result(1)
        return [e.text for e in self.s.poll() if e.kind == "final"]

    def test_corroborated(self):
        self.submit()
        self.assertEqual(self.finish(), ["Menu"])

    def test_conflicting_target(self):
        self.submit("show toolbar")
        self.assertEqual(self.finish(), [])

    def test_low_confidence(self):
        self.verify.output = ("", "")
        self.submit()
        self.assertEqual(self.finish(), [])

    def test_new_speech(self):
        self.submit()
        self.s._emit("speech")
        self.assertEqual(self.finish(), [])

    def test_stop(self):
        self.submit()
        self.s.interrupt()
        self.assertEqual(self.finish(), [])

    def test_no_job_queue(self):
        self.submit()
        first = self.s._job
        self.s._emit("speech")
        self.s._complete("show toolbar", "show toolbar", "Toolbar")
        self.assertIs(self.s._job, first)
        self.assertEqual(self.finish(), [])

    def test_sustained_noise_floor_after_loud_speech(self):
        self.assertFalse(self.s._end_of_turn(4000, "show menu", True))
        for _ in range(15):
            self.assertFalse(self.s._end_of_turn(340, "show menu", False))
        self.assertTrue(self.s._end_of_turn(340, "show menu", False))

    def test_do_not_finish_an_ongoing_repair_at_decoder_endpoint(self):
        self.assertFalse(self.s._end_of_turn(2300, "show menu actually", True))
        for _ in range(20):
            self.assertFalse(self.s._end_of_turn(50, "show menu actually", True))
        self.assertFalse(self.s._end_of_turn(2100, "show menu actually toolbar", True))
