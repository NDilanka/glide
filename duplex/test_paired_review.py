"""Extra local evidence must be independently grounded and cancellable."""

import unittest
from concurrent.futures import Future
from threading import Event
from unittest.mock import Mock

from .paired_review import PairedTarget, PairedVerifier
from .review_stream import ManualReviewStream, ReviewStream


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.stream = ReviewStream(None, None, consent=True)
        self.stream._labels = ("Menu", "Toolbar", "Calendar", "History", "History")
        self.addCleanup(self.stream.close)

    def decide(
        self,
        scene="can i find the calendar",
        free="can i find the call end her",
        main="Where can I find the calendar?",
        extra="Where can I find the calendar.",
        primary="",
    ):
        pair = PairedTarget(primary, extra)
        return self.stream._decision(scene, free, main, pair)

    def test_an_unparseable_opening_needs_independent_verbatim_agreement(self):
        self.assertEqual(self.decide(), ("final", "Calendar"))
        for change in (
            {"extra": "Where can I find calendar?"},
            {"extra": "Where can I find the toolbar?"},
            {"primary": "Toolbar"},
            {"scene": "can i find the archive"},
            {"free": ""},
            {"scene": "[unk] the calendar"},
            {"main": "Calendar", "extra": "Calendar"},
            {
                "main": "show history",
                "extra": "show history",
                "scene": "can i find history",
            },
        ):
            with self.subTest(change=change):
                self.assertEqual(self.decide(**change), ("clear", ""))

    def test_two_full_reads_cannot_outvote_a_veto_or_another_target(self):
        for key in ("scene", "free"):
            for veto in (
                "Don't show the calendar",
                "Never mind",
                "the calendar actually toolbar",
                "where can I find the calendar or the menu",
                "she asked me to find the calendar",
                "open calendar",
                "show me the calendar then send it",
                "actually never mind",
            ):
                with self.subTest(key=key, veto=veto):
                    self.assertEqual(self.decide(**{key: veto}), ("clear", ""))

    def test_verified_primary_can_be_vetoed_but_never_redirected(self):
        good = {
            "scene": "show menu",
            "free": "show menu",
            "main": "Show menu",
            "primary": "Menu",
        }
        self.assertEqual(self.decide(**good, extra="Show menu"), ("final", "Menu"))
        for text in (
            "",
            "don't show menu",
            "show the toolbar",
            "cancel",
            "show menu actually archive",
            "show the history",
            "show menu and toolbar",
            "actually toolbar",
            "show archive",
            "show menu actually",
            "show archive actually toolbar",
        ):
            self.assertEqual(self.decide(**good, extra=text), ("clear", ""))
        self.assertEqual(
            self.decide(**good, extra="show archive actually show menu"),
            ("final", "Menu"),
        )

    def test_repaired_target_must_stay_in_the_last_clause(self):
        reads = {
            "main": "Show the menu. Sorry, show the toolbar.",
            "extra": "Show the menu, sorry show the toolbar",
            "scene": "please the menu sorry show the toolbar",
            "free": "the men you sorry what about the toolbar",
        }
        self.assertEqual(self.decide(**reads), ("final", "Toolbar"))
        for text in ("the menu", "the menu sorry", "where calendar sorry toolbar"):
            self.assertEqual(self.decide(**dict(reads, free=text)), ("clear", ""))

    def test_private_readings_are_excluded_from_repr(self):
        self.assertNotIn("private", repr(PairedTarget("private", "private utterance")))


class Jobs(unittest.TestCase):
    def setUp(self):
        self.primary, self.secondary = Mock(), Mock()
        self.primary.verify.return_value = ("show the calendar", "Calendar")
        self.secondary.transcribe.return_value = "Show the calendar."
        self.verifier = PairedVerifier(self.primary, self.secondary)
        self.s = ManualReviewStream(None, self.verifier, consent=True)
        self.s._labels = ("Menu", "Calendar")
        self.s._names = [("menu", "Menu"), ("calendar", "Calendar")]
        self.s._revision = 1
        self.addCleanup(self.s.close)

    def submit(self, first="show the calendar"):
        self.s._speech_frames = [b"ab" * 1200]
        self.s._complete(first, "show the calendar", None)
        return self.s._job

    def test_only_primary_model_sees_labels_and_unscored_text_is_local(self):
        self.submit().result(timeout=2)
        events = self.s.poll()
        pcm = self.primary.verify.call_args.args[0]
        self.secondary.transcribe.assert_called_once_with(pcm)
        self.assertEqual(self.primary.verify.call_args.args[1], self.s._labels)
        self.assertEqual([e.text for e in events if e.kind == "final"], ["Calendar"])
        self.assertNotIn("Show the calendar.", [e.text for e in events])

    def test_cancel_during_secondary_decode_suppresses_completion(self):
        began, resume = Event(), Event()
        self.addCleanup(resume.set)

        def blocking(pcm):
            began.set()
            resume.wait(3)
            return "show the calendar"

        self.secondary.transcribe.side_effect = blocking
        job = self.submit()
        self.assertTrue(began.wait(2))
        self.s.interrupt()
        self.assertEqual(self.verifier.verify(b"next", self.s._labels), ("", ""))
        resume.set()
        job.result(timeout=2)
        self.assertFalse(any(e.kind in ("final", "suggest") for e in self.s.poll()))
        self.assertEqual(self.secondary.transcribe.call_count, 1)

    def test_slow_prefix_cannot_prevent_independent_review_of_a_correction(self):
        stream = ReviewStream(None, self.verifier, consent=True)
        self.addCleanup(stream.close)
        stream._labels = ("Menu", "Toolbar")
        stream._revision = 1
        old = stream._superseded = stream._job = Future()
        self.assertTrue(old.set_running_or_notify_cancel())
        stream._speech_frames = [b"ab" * 1200] * 10
        complete = "Show the menu, sorry show the toolbar"
        self.primary.verify.return_value = (complete, "")
        self.secondary.transcribe.return_value = complete
        stream._complete(
            "please the menu sorry show the toolbar",
            "the men you sorry what about the toolbar",
            None,
        )
        self.assertFalse(any(x.kind in ("final", "end") for x in stream.poll()))
        old.set_result(("Show menu", PairedTarget("Menu", "Show menu")))
        events = stream.poll()
        stream._job.result(timeout=2)
        events.extend(stream.poll())
        self.assertEqual([x.text for x in events if x.kind == "final"], ["Toolbar"])
        self.secondary.transcribe.assert_called_once_with(b"ab" * 12000)

    def test_failed_extra_decoder_cannot_silently_use_one(self):
        self.secondary.transcribe.side_effect = RuntimeError("private failure")
        self.submit().result(timeout=2)
        events = self.s.poll()
        self.assertEqual(events[-1].kind, "end")
        self.assertFalse(any(e.kind in ("final", "suggest") for e in events))
        self.assertNotIn("private", str(events))
        self.secondary.transcribe.side_effect = None
        self.assertIsInstance(
            self.verifier.verify(b"next", self.s._labels)[1], PairedTarget
        )

    def test_malformed_or_missing_transcript_is_not_evidence(self):
        for value in (None, "", "   ", "a" * 2049, [], False):
            self.secondary.transcribe.return_value = value
            self.assertEqual(self.verifier.verify(b"audio", self.s._labels), ("", ""))

    def test_only_the_paired_path_can_recover_an_unreadable_opening(self):
        self.primary.verify.return_value = ("Where can I find the calendar?", "")
        self.secondary.transcribe.return_value = "Where can I find the calendar?"
        self.submit("can i find the calendar").result(timeout=2)
        self.assertEqual(
            [e.text for e in self.s.poll() if e.kind == "final"], ["Calendar"]
        )


if __name__ == "__main__":
    unittest.main()
