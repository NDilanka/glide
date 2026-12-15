"""Exercise the attended check with simulated session events and no audio hardware."""

import contextlib
import io
import json
import queue
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from .conversation_check import CONTROL_SECONDS, ConversationCheck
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
