"""The launcher only enables direct transcription in the local voice panel."""

import contextlib
import io
import unittest

import glide_launcher as launcher


class QuestionModeTests(unittest.TestCase):
    def test_modes_require_a_local_file_and_are_mutually_exclusive(self):
        for args in (
            ["--direct-questions"],
            ["--cross-check"],
            ["--direct-questions", "--question-model", "local.bin", "--cross-check"],
        ):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    launcher.arguments(args)
                self.assertEqual(error.exception.code, 2)

    def test_only_live_conversation_gets_the_selected_mode(self):
        ready = launcher.Readiness(True, (), True, True, True, True)
        for mode in ([], ["--direct-questions"], ["--cross-check"]):
            args = launcher.arguments(["--question-model", "local.bin", *mode])
            for panel in launcher.PANELS:
                with self.subTest(mode=mode, panel=panel):
                    command = launcher.panel_command(args, ready, panel)
                    self.assertEqual(
                        "--question-model" in command, panel == "conversation"
                    )
                    for flag in ("--direct-questions", "--cross-check"):
                        self.assertEqual(
                            flag in command, panel == "conversation" and flag in mode
                        )
                    self.assertNotIn("--realtime", command)

    def test_steering_uses_a_second_model_only_when_requested(self):
        args = launcher.arguments(
            ["--verify-steering", "--question-model", "offline.bin"]
        )
        ready = launcher.Readiness(True, (), True, True, True, True)
        command = launcher.panel_command(args, ready, "steering")
        self.assertIn("duplex.steer", command)
        self.assertEqual(
            command[command.index("--question-model") + 1], str(args.question_model)
        )
        self.assertNotIn("--realtime", command)
        self.assertFalse(
            launcher.Readiness(True, (), True, False, True, True).available("steering")
        )
        for invalid in (
            ["--verify-steering"],
            ["--verify-steering", "--question-model", "folder"],
        ):
            with (
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                launcher.arguments(invalid)
