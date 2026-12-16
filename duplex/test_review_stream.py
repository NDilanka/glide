"""An early, private verification is invalidated by any resumed speech."""

import threading
import unittest

from .review_stream import ReviewStream, _joined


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
