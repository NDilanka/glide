"""The launcher only enables direct transcription in the local voice panel."""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import glide_launcher as launcher


class QuestionModeTests(unittest.TestCase):
    def test_draft_directory_only_reaches_conversation_with_explicit_mode(self):
        ready = launcher.Readiness(True, (), True, True, True, True, downloads=True)
        with TemporaryDirectory() as directory:
            (Path(directory) / "encoder.int8.onnx").touch()
            model_flags = ["--question-model", directory]
            for mode in ([], ["--cross-check"]):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit),
                ):
                    launcher.arguments([*model_flags, *mode])
            args = launcher.arguments([*model_flags, "--direct-questions"])
            for panel in launcher.PANELS:
                with self.subTest(panel=panel):
                    command = launcher.panel_command(args, ready, panel)
                    self.assertEqual(directory in command, panel == "conversation")
                    self.assertEqual(
                        "--direct-questions" in command, panel == "conversation"
                    )

    def test_extra_decoder_is_confined_to_explicit_review_panels(self):
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            launcher.arguments(["--review-parakeet", "local-directory"])
        ready = launcher.Readiness(True, (), True, True, True, True, downloads=True)
        with TemporaryDirectory() as directory:
            model = Path(directory) / "question.bin"
            model.touch()
            args = launcher.arguments(
                [
                    "--voice-web",
                    "--question-model",
                    str(model),
                    "--speech-model",
                    directory,
                    "--review-parakeet",
                    "local-directory",
                ]
            )
            for panel in launcher.PANELS:
                with self.subTest(panel=panel):
                    command = launcher.panel_command(args, ready, panel)
                    use = panel in ("downloads", "web")
                    self.assertEqual("--review-parakeet" in command, use)
                    self.assertEqual(str(args.review_parakeet) in command, use)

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
        ready = launcher.Readiness(True, (), True, True, True, True, downloads=True)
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

    def test_downloads_use_only_playwright_and_opted_in_local_voice_paths(self):
        ready = launcher.Readiness(
            False,
            ("Planner and OCR unavailable.",),
            False,
            False,
            False,
            False,
            downloads=True,
        )
        self.assertTrue(ready.available("downloads"))
        self.assertFalse(ready.available("web"))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            speech = root / "speech"
            speech.mkdir()
            question = root / "question.bin"
            question.touch()
            typed = launcher.arguments(
                [
                    "--no-edge",
                    "--speech-model",
                    str(speech),
                    "--question-model",
                    str(question),
                    "--output-dir",
                    str(root / "Results"),
                ]
            )
            expected = [sys.executable, "-B", "-m", "sim.downloads.driver"]
            self.assertEqual(
                launcher.panel_command(typed, ready, "downloads"), expected
            )

            typed.voice_web = True
            typed.edge = True
            self.assertEqual(
                launcher.panel_command(typed, ready, "downloads"),
                [
                    *expected,
                    "--edge",
                    "--speech-model",
                    str(speech),
                    "--question-model",
                    str(question),
                ],
            )
            typed.question_model = root / "missing.bin"
            self.assertEqual(
                launcher.panel_command(typed, ready, "downloads"), [*expected, "--edge"]
            )
            typed.question_model = question
            typed.speech_model = question
            self.assertEqual(
                launcher.panel_command(typed, ready, "downloads"), [*expected, "--edge"]
            )
