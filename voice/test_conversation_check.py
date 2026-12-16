"""Exercise the attended check with simulated session events and no audio hardware."""

import contextlib
import io
import json
import queue
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from .conversation_check import CONTROL_SECONDS, SCORED_QUESTIONS, ConversationCheck
from .session import AudioDiagnostics, VoiceEvent, VoiceSession


class ConversationCheckTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display unavailable: {error}")
        self.addCleanup(self.root.destroy)
        self.session = Mock(
            spec=VoiceSession,
            echo_available=True,
            question_model_id="small.en",
            filtered_frames=0,
            events=queue.SimpleQueue(),
        )
        self.session.diagnostics.return_value = AudioDiagnostics(frames=100)
        self.session.playback_pending.return_value = True
        self.out = io.StringIO()
        self.enterContext(contextlib.redirect_stdout(self.out))

    def start(self, **options):
        self.check = ConversationCheck(self.root, self.session, **options)
        self.session.start.assert_not_called()
        self.check.action.invoke()
        self.session.start.assert_called_once_with(consent=True)
        self.check.receive(VoiceEvent("ready"), time.monotonic())

    def play_question(self, text, *, outcome="went_quiet", gaps=0, expected=None):
        if expected:
            self.assertTrue(self.check.instruction.get().endswith(expected))
        self.check.action.invoke()
        now = time.monotonic()
        self.check.green(now)
        if expected:
            self.assertTrue(self.check.instruction.get().endswith(expected))
        self.session.diagnostics.return_value = AudioDiagnostics(frames=100, gaps=gaps)
        target = self.check.target
        self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
        self.check.receive(VoiceEvent("followup", text, target=target), now + 0.02)
        self.check.confirm(outcome)

    def complete_comparison_trials(self, *, include_words=False):
        self.check = ConversationCheck(
            self.root,
            self.session,
            score_questions=True,
            direct_questions=True,
            compare_questions=True,
            show_test_words=True,
        )
        self.assertFalse(self.check.word_consent.get())
        if include_words:
            self.check.words_box.invoke()
        self.check.action.invoke()
        self.check.receive(VoiceEvent("ready"), time.monotonic())
        for trial, phrase in enumerate(SCORED_QUESTIONS):
            self.check.action.invoke()
            receive = self.session.arm.call_args.kwargs["question_audio"]
            pcm = bytes([trial + 1]) * 1600
            receive(pcm, 16000)
            receive(bytes(1600), 16000)  # Only the first clip is retained.
            now = time.monotonic()
            self.check.green(now)
            target = self.check.target
            self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
            self.check.receive(
                VoiceEvent("followup", phrase, target=target), now + 0.02
            )
            self.check.confirm("went_quiet")
            receive(bytes(1600), 16000)  # Retired turn cannot write late.

    def compare_and_read_report(self, include_words):
        closed = threading.Event()
        self.session.wait_for_input_stop.side_effect = closed.wait
        calls = []

        def compare(verifier, clips, expected, *, show_words, cancelled):
            calls.append((tuple(clips), expected, show_words))
            return {"variants": {"stock": []}, "words": {"stock": ["private words"]}}

        with patch("voice.compare_question.compare", side_effect=compare):
            self.complete_comparison_trials(include_words=include_words)
            self.assertEqual(self.check.stage, "comparing")
            self.assertFalse(calls)
            self.session.close.assert_called_once()
            closed.set()
            deadline = time.monotonic() + 3
            while not self.check.status:
                self.assertLess(time.monotonic(), deadline)
                self.root.update()
                time.sleep(0.01)
        self.assertEqual(
            calls,
            [
                (
                    tuple((bytes([i]) * 1600, 16000) for i in (1, 2, 3)),
                    SCORED_QUESTIONS,
                    include_words,
                )
            ],
        )
        self.assertEqual(self.check.comparison.clips, [None] * 3)
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["diagnostic"], {"variants": {"stock": []}})
        self.assertEqual(len(report["trials"]), 3)
        return report

    def test_word_output_requires_separate_unchecked_opt_in(self):
        report = self.compare_and_read_report(False)
        self.assertNotIn("diagnostic_words", report)
        self.assertNotIn("private words", self.out.getvalue())

    def test_comparison_includes_words_only_after_checking_box(self):
        report = self.compare_and_read_report(True)
        self.assertEqual(report["diagnostic_words"], {"stock": ["private words"]})

    def test_close_cancels_inflight_comparison_and_clears_clips(self):
        started, stopped = threading.Event(), threading.Event()

        def compare(verifier, clips, expected, *, show_words, cancelled):
            started.set()
            cancelled.wait(3)
            stopped.set()
            return {"variants": {}, "words": {"stock": ["late words"]}}

        with patch("voice.compare_question.compare", side_effect=compare):
            self.complete_comparison_trials(include_words=True)
            self.assertTrue(started.wait(2))
            with patch.object(self.root, "destroy"):
                self.check.close()
            self.assertTrue(stopped.wait(2))
            self.assertEqual(self.check.comparison.clips, [None] * 3)
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["diagnostic"], {"status": "cancelled"})
        self.assertNotIn("diagnostic_words", report)

    def test_comparison_deadline_cancels_while_waiting_for_capture_closure(self):
        self.session.wait_for_input_stop.side_effect = threading.Event().wait
        with patch("voice.compare_question.compare") as compare:
            self.complete_comparison_trials()
            self.check.deadline = time.monotonic() - 1
            self.check.tick()
            compare.assert_not_called()
        self.assertTrue(self.check.cancel_comparison.is_set())
        self.assertEqual(self.check.comparison.clips, [None] * 3)
        self.assertEqual(
            json.loads(self.out.getvalue())["diagnostic"], {"status": "timed_out"}
        )

    def test_three_scripted_questions_match_exact_spoken_words(self):
        self.start(score_questions=True)
        for expected, recognized in (
            ("What is on the screen?", "what is on the screen"),
            ("Where is the menu?", " WHERE is the menu? "),
            ("Can you read the text?", "Can you read  the text!"),
        ):
            self.play_question(recognized, expected=expected)
            self.assertNotIn(recognized, self.out.getvalue())

        report = json.loads(self.out.getvalue())
        self.assertTrue(report["score_questions"])
        self.assertFalse(report["control_only"])
        self.assertTrue(report["complete"])
        self.assertTrue(report["passed"])
        self.assertEqual([row["trial"] for row in report["trials"]], [1, 2, 3])
        for row in report["trials"]:
            self.assertFalse(row["control"])
            self.assertIs(row["matched_exact"], True)

    def test_direct_check_separates_raw_match_from_accepted_words(self):
        self.start(score_questions=True, direct_questions=True)
        for text in ("what is on the screen", "where is the menu", "private words"):
            self.check.action.invoke()
            now = time.monotonic()
            self.check.green(now)
            target = self.check.target
            self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
            self.session.arm.call_args.kwargs["question_probe"]({}, text)
            kind = "followup" if text.startswith("what") else "unheard"
            self.check.receive(VoiceEvent(kind, text, target=target), now + 0.1)
            self.check.confirm("went_quiet")

        self.assertNotIn("private", self.out.getvalue())
        report = json.loads(self.out.getvalue())
        self.assertTrue(report["direct_questions"])
        self.assertFalse(report["cross_check"])
        self.assertFalse(report["passed"])
        self.assertEqual(report["version"], 6)
        self.assertEqual(report["direct_model"], "small.en")
        rows = report["trials"]
        self.assertEqual([t["direct_exact"] for t in rows], [True, True, False])
        self.assertEqual(
            [t["direct_boundary_omission"] for t in rows], ["exact", "exact", "other"]
        )
        self.assertEqual([t["matched_exact"] for t in rows], [True, False, False])
        self.assertEqual([t["draft_exact"] for t in rows], [None, True, False])
        for row in rows:
            self.assertFalse(
                {"primary_exact", "primary_confident", "verifier_exact"} & row.keys()
            )

    def test_review_only_diagnostic_counts_exact_drafts_separately(self):
        from .question_verifier import PARAKEET_ID

        self.session.question_model_id = PARAKEET_ID
        self.start(score_questions=True, direct_questions=True)
        for words in SCORED_QUESTIONS:
            self.check.action.invoke()
            now = time.monotonic()
            self.check.green(now)
            target = self.check.target
            self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
            self.session.arm.call_args.kwargs["question_probe"]({}, words)
            self.check.receive(VoiceEvent("unheard", words, target=target), now + 0.1)
            self.check.confirm("went_quiet")
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["direct_model"], PARAKEET_ID)
        self.assertTrue(report["direct_draft_only"])
        self.assertTrue(report["passed"])
        for trial in report["trials"]:
            self.assertTrue(trial["draft_offered"] and trial["draft_exact"])
            self.assertFalse(trial["followup"] or trial["matched_exact"])

    def test_rejected_endpoint_records_only_flags_for_its_own_trial(self):
        self.start(score_questions=True)
        scores = []
        for i in range(3):
            self.check.action.invoke()
            score = self.session.arm.call_args.kwargs["question_probe"]
            scores.append(score)
            now = time.monotonic()
            self.check.green(now)
            target = self.check.target
            self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
            score({"text": "private words"}, "Where is the menu?")
            self.check.receive(
                VoiceEvent("unheard", "private words", target=target), now + 0.1
            )
            self.check.confirm("went_quiet")
        self.assertEqual(len(set(scores)), 3)
        self.assertNotIn("private", self.out.getvalue())
        report = json.loads(self.out.getvalue())
        self.assertFalse(report["passed"])
        self.assertEqual(
            [t["verifier_exact"] for t in report["trials"]], [False, True, False]
        )
        self.assertFalse(any(t["matched_exact"] for t in report["trials"]))

    def test_suggested_words_are_scored_separately_and_discarded(self):
        self.start(score_questions=True, cross_check=True)
        for text in ("What is on the screen?", "private words", ""):
            self.check.action.invoke()
            now = time.monotonic()
            self.check.green(now)
            target = self.check.target
            self.check.receive(VoiceEvent("yield", target=target), now + 0.01)
            self.check.receive(VoiceEvent("unheard", text, target=target), now + 0.02)
            self.check.confirm("went_quiet")
        report = json.loads(self.out.getvalue())
        self.assertTrue(report["cross_check"])
        self.assertEqual(report["version"], 4)
        self.assertEqual(report["trials"][0]["max_echo_ms"], 0)
        self.assertFalse(report["passed"])
        self.assertEqual(
            [t["draft_exact"] for t in report["trials"]], [True, False, None]
        )
        self.assertFalse(any(t["matched_exact"] for t in report["trials"]))
        self.assertNotIn("private", self.out.getvalue())

    def test_scripted_recognition_rejects_different_words_and_keeps_text_private(self):
        self.start(score_questions=True)
        self.play_question("what is on the screen private")
        self.play_question("where is menu")
        self.play_question("read can you the text")

        report = json.loads(self.out.getvalue())
        self.assertFalse(report["passed"])
        self.assertTrue(report["complete"])
        self.assertNotIn("private", self.out.getvalue())
        self.assertEqual(
            [row["matched_exact"] for row in report["trials"]], [False] * 3
        )

    def test_scripted_pass_requires_no_capture_gaps(self):
        self.start(score_questions=True)
        self.play_question("what is on the screen", gaps=1)
        self.play_question("where is the menu")
        self.play_question("can you read the text")

        report = json.loads(self.out.getvalue())
        self.assertFalse(report["passed"])
        self.assertTrue(report["trials"][0]["matched_exact"])
        self.assertEqual(report["trials"][0]["gaps"], 1)

    def test_scripted_pass_requires_heard_quiet(self):
        self.start(score_questions=True)
        self.play_question("what is on the screen")
        self.play_question("where is the menu", outcome="kept_speaking")
        self.play_question("can you read the text", outcome="skip_mistimed")

        report = json.loads(self.out.getvalue())
        self.assertFalse(report["passed"])
        self.assertTrue(report["complete"])

    def test_scripted_check_can_be_declined_before_audio_consent(self):
        check = ConversationCheck(self.root, self.session, score_questions=True)
        with patch.object(self.root, "destroy") as destroy:
            check.cancel.invoke()

        destroy.assert_called_once_with()
        self.session.start.assert_not_called()
        self.session.close.assert_called_once_with()
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["status"], "declined")
        self.assertEqual(report["trials"], [])

    def test_scripted_check_times_out_while_waiting_for_the_first_trial(self):
        self.start(score_questions=True)
        self.check.deadline = time.monotonic() - 1
        self.check.tick()

        self.session.close.assert_called_once_with()
        report = json.loads(self.out.getvalue())
        self.assertEqual(report["status"], "timed_out")
        self.assertFalse(report["complete"])
        self.assertEqual(report["trials"], [])

    def play_control(self):
        self.check.action.invoke()
        self.check.green(time.monotonic() - CONTROL_SECONDS - 0.1)
        self.check.ask()
        self.check.confirm("kept_speaking")

    def test_default_starts_with_a_silent_control_and_accepts_any_question(self):
        self.start()
        self.play_control()
        for _ in range(3):
            self.play_question("How big is the window?")

        report = json.loads(self.out.getvalue())
        self.assertTrue(report["passed"])
        self.assertFalse(report["control_only"])
        self.assertNotIn("score_questions", report)
        self.assertEqual(
            [row["control"] for row in report["trials"]], [True] + [False] * 3
        )
        self.assertTrue(all("matched_exact" not in row for row in report["trials"]))

    def test_control_only_finishes_after_one_silent_trial(self):
        self.start(control_only=True)
        self.play_control()

        report = json.loads(self.out.getvalue())
        self.assertTrue(report["passed"])
        self.assertTrue(report["control_only"])
        self.assertEqual(len(report["trials"]), 1)
        self.assertNotIn("matched_exact", report["trials"][0])


class ScoringTests(unittest.TestCase):
    def test_comparison_requires_both_direct_and_scored_modes(self):
        for options in (
            {"compare_questions": True, "direct_questions": True},
            {"compare_questions": True, "score_questions": True},
            {"show_test_words": True},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                ConversationCheck(None, None, **options)

    def test_secondary_match_is_independent_of_question_acceptance(self):
        import sys
        from types import SimpleNamespace

        from .conversation_check import QuestionScore
        from .followup import Followup

        original = "where is the menu"
        for words, confidence, expected in (
            (original, 1.0, original),
            (original, 0.3, None),
            ("wear is the private phrase", 1.0, None),
        ):
            with self.subTest(words=words, confidence=confidence):
                primary = {
                    "text": words,
                    "result": [
                        {"word": word, "conf": confidence} for word in words.split()
                    ],
                }
                model = Mock()
                model.Result.return_value = json.dumps(primary)
                verifier = Mock(return_value=original)
                probe = QuestionScore("Where is the menu?")
                with patch.dict(
                    sys.modules,
                    vosk=SimpleNamespace(KaldiRecognizer=Mock(return_value=model)),
                ):
                    decoder = Followup(None, 16000, verifier, probe=probe)
                    self.assertEqual(decoder.feed(bytes(1600)), expected)
                    self.assertIsNone(decoder.suggestion)
                self.assertEqual(
                    probe.flags,
                    {
                        "primary_exact": words == original,
                        "primary_confident": confidence == 1.0,
                        "verifier_exact": True,
                    },
                )
                self.assertNotIn("private", repr(vars(probe)))
                verifier.assert_called_once()

    def test_non_diagnostic_sessions_cannot_start_scoring(self):
        with (
            contextlib.closing(
                VoiceSession(vocabulary="hybrid", review_questions=True)
            ) as session,
            self.assertRaises(ValueError),
        ):
            session.arm(Mock(), question_probe=Mock())


class BoundaryScoreTests(unittest.TestCase):
    def test_only_unique_contiguous_script_fragments_identify_an_edge(self):
        from .conversation_check import QuestionScore

        for expected, heard, omission in (
            ("Can you read the text?", "can you read the text", "exact"),
            ("Can you read the text?", "read the text", "leading"),
            ("Can you read the text?", "can you read", "trailing"),
            ("Can you read the text?", "you read", "both"),
            ("Can you read the text?", "you", "other"),
            ("Can you read the text?", "can you the text", "other"),
            ("Can you read the text?", "private words", "other"),
            ("Is it red or is it blue?", "is it", "other"),
            ("Where is the menu?", "", None),
        ):
            with self.subTest(heard=heard):
                score = QuestionScore(expected, direct=True)
                score({}, heard)
                self.assertEqual(score.flags["direct_boundary_omission"], omission)
                self.assertNotIn("private", repr(vars(score)))
