"""An early, private verification is invalidated by any resumed speech."""

import threading
import unittest
from unittest.mock import patch

from .review_stream import ManualReviewStream, ReviewStream, _joined


class Checks(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        self.stream = ReviewStream(None, self, consent=True)
        self.stream._labels = ("Menu", "Toolbar")
        self.stream._revision = 1
        self.addCleanup(self.stream.close)
        self.addCleanup(self.resume.set)

    def verify(self, pcm, labels):
        self.calls.append(len(pcm))
        self.entered.set()
        self.resume.wait(3)
        return (
            ("show the menu", "Menu")
            if len(self.calls) == 1
            else ("show the menu actually the toolbar", "Toolbar")
        )

    def feed(self, level=0, words="show the menu"):
        self.stream._speech_frames.append(bytes(2400))
        return self.stream._end_of_turn(level, words, True)

    def start(self):
        self.feed(3000)
        for _ in range(6):
            self.assertFalse(self.feed())
        self.assertTrue(self.entered.wait(1))

    def finals(self):
        return [event.text for event in self.stream.poll() if event.kind == "final"]

    def test_quiet_guard_can_reuse_private_decode(self):
        self.start()
        self.stream._job.result(1)
        for _ in range(16):
            self.assertFalse(self.feed())
            self.assertFalse(self.finals())
        self.assertTrue(self.feed())
        self.stream._complete("show the menu", "show the menu", "Menu")
        self.assertEqual(self.finals(), ["Menu"])
        self.assertEqual(len(self.calls), 1)

    def test_longer_room_pause_is_opt_in_and_does_not_delay_clean_speech(self):
        for extended, level, expected in (
            (False, 55, 23), (True, 55, 35), (True, 0, 23),
        ):
            with self.subTest(extended=extended, level=level):
                self.stream = ReviewStream(None, self, consent=True, extended_pauses=extended)
                self.addCleanup(self.stream.close)
                self.feed(3000)
                for _ in range(expected - 1):
                    self.assertFalse(self.feed(level))
                self.assertTrue(self.feed(level))

    def test_soft_correction_restarts_extended_pause(self):
        self.stream = ReviewStream(None, self, consent=True, extended_pauses=True)
        self.addCleanup(self.stream.close)
        self.feed(3000)
        for _ in range(30):
            self.assertFalse(self.feed(55))
        self.assertFalse(self.feed(240))
        # The rise is packet one of a new quiet interval. Its level is still
        # below the peak-relative threshold.
        self.assertEqual(self.stream._pause, 1)
        for _ in range(33):
            self.assertFalse(self.feed(55, "show the menu actually the toolbar"))
        self.assertTrue(self.feed(55, "show the menu actually the toolbar"))

    def test_resumed_speech_invalidates_completed_work(self):
        self.start()
        self.stream._job.result(1)
        self.assertFalse(self.feed(1800))
        self.assertFalse(self.finals())
        words = "show the menu actually the toolbar"
        for _ in range(23):
            ended = self.feed(0, words)
        self.assertTrue(ended)
        self.stream._complete(words, words, "Toolbar")
        self.stream._job.result(1)
        self.assertEqual(self.finals(), ["Toolbar"])
        self.assertGreater(self.calls[1], self.calls[0])

    def test_change_during_blocked_pass_does_not_queue_or_publish(self):
        self.resume.clear()
        self.start()
        self.feed(1300)
        for _ in range(23):
            self.feed()
        self.stream._complete("show the menu", "do not show the menu", None)
        self.resume.set()
        self.stream._job.result(1)
        self.assertEqual(self.finals(), [])
        self.assertEqual(len(self.calls), 1)

    def wait_for_prefix_after_correction(
        self, words="show the menu actually the toolbar", label="Toolbar"
    ):
        self.resume.clear()
        self.start()
        prefix = self.stream._job
        self.feed(1800, words)
        for _ in range(23):
            ended = self.feed(0, words)
        self.assertTrue(ended)
        self.stream._complete(words, words, label)
        self.stream._reset_turn()
        self.assertFalse(any(e.kind in ("end", "final") for e in self.stream.poll()))
        self.assertEqual(len(self.calls), 1)
        return prefix

    def test_slow_prefix_pass_cannot_drop_a_completed_correction(self):
        prefix = self.wait_for_prefix_after_correction()
        self.resume.set()
        prefix.result(1)
        events = self.stream.poll()
        self.stream._job.result(1)
        events.extend(self.stream.poll())
        self.assertEqual([e.text for e in events if e.kind == "final"], ["Toolbar"])
        self.assertEqual(sum(e.kind == "end" for e in events), 1)
        self.assertEqual(len(self.calls), 2)
        self.assertGreater(self.calls[1], self.calls[0])

    def test_conversational_correction_without_simple_provider_label(self):
        prefix = self.wait_for_prefix_after_correction(
            "point out the menu make that the toolbar", None
        )
        self.resume.set()
        prefix.result(1)
        finals = self.finals()
        self.stream._job.result(1)
        self.assertEqual(finals + self.finals(), ["Toolbar"])
        self.assertEqual(len(self.calls), 2)

    def test_new_speech_retires_deferred_full_turn(self):
        prefix = self.wait_for_prefix_after_correction()
        self.stream._emit("speech")
        self.resume.set()
        prefix.result(1)
        self.assertIsNone(self.stream._deferred_pcm)
        self.assertFalse(self.finals())
        self.assertEqual(len(self.calls), 1)

    def test_stop_retires_deferred_full_turn(self):
        prefix = self.wait_for_prefix_after_correction()
        self.stream.interrupt()
        self.resume.set()
        prefix.result(1)
        self.assertIsNone(self.stream._deferred_pcm)
        self.assertFalse(self.finals())
        self.assertEqual(len(self.calls), 1)

    def test_interrupt_discards_blocked_pass(self):
        self.resume.clear()
        self.start()
        self.stream.interrupt()
        self.resume.set()
        self.stream._job.result(1)
        self.assertEqual(self.finals(), [])
        self.assertIsNone(self.stream._scratch)

    def test_soft_correction_after_asymmetric_pause_restarts_guard(self):
        self.start()
        self.stream._job.result(1)
        for _ in range(16):
            self.assertFalse(self.feed())
        # A new quiet consonant may be much softer than the previous vowel.
        self.assertFalse(self.feed(20))
        self.assertIsNone(self.stream._scratch)
        self.assertFalse(self.finals())

    def test_join_removes_only_interior_all_zero_blocks(self):
        quiet = bytes(2400)
        consonant = bytes([1]) + bytes(2399)
        lead = [quiet] * 9
        tail = [quiet] * 12
        frames = [*lead, consonant, *([quiet] * 13), consonant, *tail]
        self.assertEqual(
            _joined(frames),
            b"".join([*lead, consonant, *([quiet] * 5), consonant, *tail]),
        )
        self.assertEqual(_joined([consonant] * 20), consonant * 20)

    def test_intermittent_noise_finishes_only_after_two_full_pause_windows(self):
        for levels in ((0, 1, 4, 6, 3), (17, 22, 40, 67, 70, 58, 29, 19)):
            with self.subTest(levels=levels):
                self.stream._reset_turn()
                self.feed(3000)
                for i in range(55):
                    if self.feed(levels[i % len(levels)]):
                        break
                else:
                    self.fail("Intermittent low-level noise kept the turn open")
                self.assertGreaterEqual(i + 1, 2 * self.stream._GUARD)
                self.assertIsNone(self.stream._scratch)

    def test_louder_sound_or_revised_text_during_noise_keeps_listening(self):
        self.feed(3200)
        for i in range(2 * self.stream._GUARD - 1):
            self.assertFalse(self.feed((2, 18, 31)[i % 3]))
        self.assertFalse(self.feed(85))
        for i in range(12):
            self.assertFalse(self.feed((2, 18, 31)[i % 3], "show the menu actually"))

    def test_non_silent_tail_gets_full_verification(self):
        self.feed(4000)
        for _ in range(23):
            self.feed(220)
        self.assertFalse(self.calls)
        self.stream._complete("show the menu", "show the menu", "Menu")
        self.stream._job.result(1)
        self.assertEqual(self.calls, [2400 * 24])


class SealedManualEvidenceTests(unittest.TestCase):
    labels = ("Menu", "Toolbar")

    def setUp(self):
        self.stream = ManualReviewStream(None, self, consent=True)
        self.stream._labels = self.labels
        self.stream._names = [(name.casefold(), name) for name in self.labels]
        self.stream._revision = 1
        self.calls = 0
        self.addCleanup(self.stream.close)

    def verify(self, pcm, labels):
        self.calls += 1
        return "Show the toolbar", "Toolbar"

    def test_impossible_decisions_end_without_an_independent_decode(self):
        for scene, free in (
            ("show the offscreen map", "show the toolbar"),
            ("", "locate the toolbar"),
            ("show the toolbar", "don't show the toolbar"),
            ("show the toolbar", "click the toolbar"),
        ):
            with self.subTest(scene=scene, free=free):
                for whisper in ("show the toolbar", "menu", "", "click menu"):
                    for target in ("", *self.labels):
                        self.assertEqual(
                            self.stream._decision(scene, free, whisper, target),
                            ("clear", ""),
                        )
                self.stream._speech_frames.append(bytes(2400))
                self.stream._ring.append(bytes(2400))
                self.stream._complete(scene, free, "Toolbar")
                self.assertEqual([e.kind for e in self.stream.poll()], ["clear", "end"])
                self.assertFalse(self.stream._speech_frames or self.stream._ring)
                self.assertIsNone(self.stream._job)
                self.assertEqual(self.calls, 0)

    def test_bare_scene_label_repairs_and_free_reader_noise_still_get_verified(self):
        for scene, free in (
            ("toolbar", "show the toolbar"),
            (
                "show the menu actually the toolbar",
                "show the menu actually the toolbar",
            ),
            ("show the toolbar", "or uh maybe"),
            (
                "show the menu actually actually the toolbar",
                "sure the menu actually actually the toolbar",
            ),
        ):
            with self.subTest(scene=scene, free=free):
                before = self.calls
                expected = self.stream._decision(
                    scene, free, "Show the toolbar", "Toolbar"
                )
                self.stream._complete(scene, free, "Toolbar")
                self.stream._job.result(1)
                self.assertEqual(self.calls, before + 1)
                events = self.stream.poll()
                self.assertIn(
                    ("partial", "Show the toolbar"), [(e.kind, e.text) for e in events]
                )
                self.assertEqual((events[-2].kind, events[-2].text), expected)
                self.assertEqual(events[-1].kind, "end")


class RepeatedCueTests(unittest.TestCase):
    def setUp(self):
        self.s = ReviewStream(None, None, consent=True)
        self.addCleanup(self.s.close)
        self.s._labels = ("Charts", "Notes", "Drafts")
        self.first = "find the charts actually actually the notes"
        self.other = "fine the charts actually actually the notes"
        self.words = "Find the charts, actually the notes."

    def test_repeated_cue_with_same_whisper_request(self):
        for cue in ("actually", "sorry"):
            first, free, words = [
                s.replace("actually", cue) for s in (self.first, self.other, self.words)
            ]
            with self.subTest(cue=cue):
                self.assertEqual(
                    self.s._decision(first, free, words, ""), ("final", "Notes")
                )

    def test_cannot_override_conflict_negation_or_unknown_word(self):
        for free, words, verified in (
            (self.other, self.words, "Drafts"),
            (self.other, self.words.replace("notes", "drafts"), ""),
            (self.other.replace("fine", "cancel"), self.words, ""),
            (self.other.replace("fine", "[unk]"), self.words, ""),
            (self.other.replace("fine", "ignore"), self.words, ""),
            (self.other.replace("fine", "delete"), self.words, ""),
            (self.other.replace("fine", "never"), self.words, ""),
            (self.other.replace("notes", "drafts"), self.words, ""),
            (self.other, "don't " + self.words, ""),
            (self.other, self.words + " and save them", ""),
            (self.other, self.words.replace("actually", "sorry"), ""),
            (self.other.replace("actually actually", "actually"), self.words, ""),
            (
                self.other.replace("actually actually", "actually [unk] actually"),
                self.words,
                "",
            ),
        ):
            with self.subTest(free=free, words=words, verified=verified):
                self.assertEqual(
                    self.s._decision(self.first, free, words, verified), ("clear", "")
                )

    def test_ambiguous_label_or_literal_repair_stays_clear(self):
        for extra in ("Notes", "Actually Notes", "Charts Actually Actually The Notes"):
            self.s._labels = ("Charts", "Notes", extra)
            self.assertEqual(
                self.s._decision(self.first, self.other, self.words, ""), ("clear", "")
            )

    def test_ordinary_repeated_words_are_preserved(self):
        self.assertEqual(
            self.s._decision(
                "find charts charts", "find charts charts", "find charts", ""
            ),
            ("clear", ""),
        )


class PendingRequestBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.start = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.words = ""
        self.stream = ReviewStream(None, self, consent=True)
        self.stream._labels = ("Menu", "Calendar")
        self.stream._names = [("menu", "Menu"), ("calendar", "Calendar")]
        self.stream._revision = 1
        self.addCleanup(self.stream.close)
        self.addCleanup(self.release.set)

    def verify(self, pcm, labels):
        self.calls.append(pcm)
        if len(self.calls) == 1:
            self.start.set()
            self.release.wait(3)
            return "show the menu", "Menu"
        return self.words, "Calendar"

    def pending(self, first, free=None, *, blocked=False):
        self.prefix = bytes([1]) * 2400
        self.suffix = bytes([2]) * 2400
        self.stream._speech_frames = [self.prefix]
        self.stream._complete(first, free if free is not None else first, "Menu")
        self.assertTrue(self.start.wait(1))
        job = self.stream._job
        self.stream._reset_turn()
        self.stream._ring.append(self.suffix)
        self.stream._emit("speech")
        if not blocked:
            self.release.set()
            job.result(1)
        return job

    def complete(self, second):
        self.stream._complete(second, second, "Calendar")
        self.stream._job.result(1)
        events = self.stream.poll()
        self.assertEqual(sum(e.kind == "end" for e in events), 1)
        return [(e.kind, e.text) for e in events if e.kind in ("final", "suggest")]

    def test_two_separate_imperatives_never_offer_second(self):
        self.words = "find the calendar"
        self.pending("show the menu")
        self.assertEqual(self.complete("find the calendar"), [])

    def test_explicit_resumed_correction_requires_full_audio_and_evidence(self):
        self.words = "show the menu no i mean the calendar"
        self.pending("show the menu")
        self.assertEqual(
            self.complete("no i mean the calendar"), [("final", "Calendar")]
        )
        self.assertEqual(self.calls[-1], self.prefix + self.suffix)

    def test_pause_between_words_preserves_first_audio(self):
        self.words = "please find the calendar"
        self.pending("please find")
        self.assertEqual(self.complete("the calendar"), [("final", "Calendar")])
        self.assertEqual(self.calls[-1], self.prefix + self.suffix)

    def test_resumed_veto_stays_clear_even_if_verifier_drops_it(self):
        self.words = "show the menu"
        self.pending("show the menu")
        self.assertEqual(self.complete("cancel that"), [])

    def test_explicit_correction_with_a_new_verb_stays_eligible(self):
        self.words = "show the menu actually find the calendar"
        self.pending("show the menu")
        self.assertEqual(
            self.complete("actually find the calendar"), [("final", "Calendar")]
        )
        self.assertEqual(self.calls[-1], self.prefix + self.suffix)

    def test_initial_veto_survives_resumed_request(self):
        self.words = "actually find the calendar"
        self.pending("never show the menu")
        self.assertEqual(self.complete("actually find the calendar"), [])

    def test_slow_check_retains_packets_that_would_fall_out_of_preroll(self):
        from .checked_stream import CheckedStream

        prefix = bytes([1]) * 2400
        self.stream._pending_frames = [prefix]
        self.stream._active_check = (object(), "please find", "please find")
        packets = [bytes([i]) * 2400 for i in range(2, 32)]
        with patch.object(
            CheckedStream, "audio", lambda stream, block: stream._ring.append(block)
        ):
            for block in packets:
                self.stream.audio(block)
        self.stream._emit("speech")
        self.assertEqual(self.stream._speech_frames, [prefix, *packets])

    def test_combined_check_waits_for_previous_inference_without_using_its_result(self):
        self.words = "please find the calendar"
        job = self.pending("please find", blocked=True)
        self.stream._complete("the calendar", "the calendar", None)
        self.stream._reset_turn()
        self.assertFalse(any(e.kind in ("final", "end") for e in self.stream.poll()))
        self.release.set()
        job.result(1)
        events = self.stream.poll()
        self.stream._job.result(1)
        events.extend(self.stream.poll())
        self.assertEqual([e.text for e in events if e.kind == "final"], ["Calendar"])
        self.assertEqual(self.calls, [self.prefix, self.prefix + self.suffix])

    def test_overlong_pending_audio_fails_closed(self):
        from .checked_stream import CheckedStream

        block = bytes([1]) * 2400
        self.stream._pending_frames = [block] * 400
        self.stream._active_check = (object(), "show the menu", "show the menu")
        self.stream._ring.extend([block] * self.stream._ring.maxlen)
        with patch.object(
            CheckedStream, "audio", lambda stream, packet: stream._ring.append(packet)
        ):
            for _ in range(20):
                self.stream.audio(block)
        self.assertEqual(len(self.stream._pending_frames), 401)
        self.stream._emit("speech")
        self.stream._complete(
            "actually the calendar", "actually the calendar", "Calendar"
        )
        events = self.stream.poll()
        self.assertIn("end", [e.kind for e in events])
        self.assertFalse(self.calls)
        self.assertFalse(any(e.kind in ("final", "suggest") for e in events))

    def test_new_activation_discards_displaced_request(self):
        self.words = "find the calendar"
        self.pending("show the menu")
        self.stream.interrupt()
        self.stream._speech_frames = [self.suffix]
        self.assertEqual(self.complete("find the calendar"), [("final", "Calendar")])
        self.assertEqual(self.calls[-1], self.suffix)
