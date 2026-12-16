"""Offline utterance-verification checks. Set GLIDE_WHISPER_MODEL for real audio."""

import os
import shutil
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .steer_verify import Verifier, _context, _dll_dirs, _load_dlls, _samples, _target


class VerifyIntentTests(unittest.TestCase):
    def test_punctuation_compounds_and_corrections(self):
        labels = ("File Menu", "Toolbar", "Music Library")
        for text, expected in (
            ("Show the File Menu. Actually, the tool bar!", "Toolbar"),
            ("Where is the toolbar? No, I mean the music library.", "Music Library"),
            ("Glide, please circle the file-menu.", "File Menu"),
        ):
            with self.subTest(text=text):
                self.assertEqual(_target(text, labels, _context(labels)), expected)

    def test_negation_tie_chatter_missing_and_hallucination(self):
        labels = ("File Menu", "File-Menu", "Toolbar", "Calendar")
        for text in (
            "Don't show the Calendar.",
            "Show the calendar? Actually, not the toolbar.",
            "No, show the toolbar.",
            "Show me the file menu.",
            "Where's the library?",
            "It said show the toolbar.",
            "Show the toolbar and the calendar.",
            "Show the calendar, then click the toolbar.",
            "[music] Show the toolbar.",
            "Toolbar, Calendar, File Menu.",
            "Show the toolbar. Actually, the file menu.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_target(text, labels, _context(labels)), "")
        echo = ("Show", "The", "Calendar")
        self.assertEqual(_target("Show the calendar.", echo, _context(echo)), "")

    def test_spoken_indirect_locator_requires_a_complete_unique_subject(self):
        labels = ("Project Map", "Inbox", "Print Queue", "Print-Queue")
        for words, target in (
            ("Would you tell me where the project map is?", "Project Map"),
            ("Find me an inbox.", "Inbox"),
            ("Find the project map, sorry the inbox.", "Inbox"),
            ("Tell me where the print queue is.", ""),
            ("Tell me where the offscreen inbox is.", ""),
            ("Tell me where the inbox is and click it.", ""),
            ("I could tell me where the inbox is.", ""),
            ("Don't tell me where the inbox is.", ""),
        ):
            self.assertEqual(_target(words, labels, _context(labels)), target)

    def test_ocr_symbols_and_polite_endings_keep_their_literal_meaning(self):
        labels = ("C++", "Inbox", "Inbox Please")
        for words, target in (
            ("Would you mind highlighting C++?", "C++"),
            ("Would you mind highlighting C?", ""),
            ("Point to the inbox please", ""),
            ("Would you mind highlighting Inbox for me?", "Inbox"),
            ("Please point at the private inbox for me", ""),
        ):
            with self.subTest(words=words):
                self.assertEqual(_target(words, labels, _context(labels)), target)

    def test_context_groups_short_names_and_keeps_commands_as_isolated_words(self):
        labels = (
            "Climate Record",
            "Show Climate Record",
            "Click this",
            "Not Now",
            "I Meant Inbox",
            "Team\nInbox",
        )
        terms = set(_context(labels).split(", "))
        self.assertIn("Climate Record", terms)
        self.assertTrue({"Show", "Click", "this", "Team", "Inbox"} <= terms)
        self.assertFalse(
            {
                "Show Climate Record",
                "Click this",
                "Not Now",
                "I Meant Inbox",
                "Team Inbox",
            }
            & terms
        )
        self.assertEqual(_target("Show Climate Record", labels, _context(labels)), "")
        many = tuple(f"Project {n}" for n in range(81))
        self.assertEqual(len(_context(many).split(", ")), 80)
        self.assertNotIn("Project ", _context(many))

    def test_one_decode_confidence_prompt_scope_and_no_prior_turn(self):
        verify = Verifier.__new__(Verifier)
        verify._lock = Lock()
        verify._paths = ()
        model = verify._model = Mock()
        model._params = SimpleNamespace(initial_prompt="")
        samples = [0] * 16000
        with (
            patch("duplex.steer_verify._samples", return_value=samples),
            patch(
                "duplex.steer_verify._confident_words", return_value=True
            ) as supported,
        ):
            segment = SimpleNamespace(text="Find the calendar!", probability=0.9)
            model.transcribe.return_value = [segment]
            self.assertEqual(
                verify.verify(b"pcm", ("Calendar", "File Menu")),
                ("Find the calendar!", "Calendar"),
            )
            model.transcribe.assert_called_once()
            self.assertEqual(
                model.transcribe.call_args.kwargs["initial_prompt"],
                "Calendar, File Menu",
            )
            self.assertEqual(model._params.initial_prompt, "")
            segment.probability = float("nan")
            self.assertEqual(
                verify.verify(b"pcm", ("Photos",)), ("Find the calendar!", "")
            )
            self.assertEqual(
                model.transcribe.call_args.kwargs["initial_prompt"], "Photos"
            )
            supported.assert_called_once()
            segment.probability = 0.9
            supported.return_value = False
            self.assertEqual(
                verify.verify(b"pcm", ("Calendar",)), ("Find the calendar!", "")
            )
            verify._lock.acquire()
            try:
                self.assertEqual(verify.verify(b"pcm", ("Calendar",)), ("", ""))
            finally:
                verify._lock.release()
            self.assertEqual(model.transcribe.call_count, 4)

    def test_weak_grounding_only_retries_the_same_substantive_request(self):
        verify = Verifier.__new__(Verifier)
        verify._lock = Lock()
        verify._paths = ()
        model = verify._model = Mock()
        model._params = SimpleNamespace(initial_prompt="")
        for first, second, result, count in (
            ("Show Notes", "show the notes", ("show the notes", "Notes"), 2),
            ("Show Notes", "locate notes", ("Show Notes", ""), 2),
            ("Show Notes", "find mail", ("", ""), 2),
            ("Show Notes", "show notes and mail", ("", ""), 2),
            ("Show Notes", "don't show notes", ("", ""), 2),
            ("Show private Notes", "show notes", ("Show private Notes", ""), 1),
        ):
            model.reset_mock()
            model.transcribe.side_effect = [
                [SimpleNamespace(text=first, probability=0.55)],
                [SimpleNamespace(text=second, probability=0.93)],
            ]
            with (
                patch("duplex.steer_verify._samples", return_value=[0] * 16000),
                patch("duplex.steer_verify._confident_words", return_value=True),
            ):
                self.assertEqual(verify.verify(b"pcm", ("Notes", "Mail")), result)
            self.assertEqual(model.transcribe.call_count, count)
            self.assertEqual(model._params.initial_prompt, "")

    def test_silence_steady_tone_noise_and_oversize_reject_before_decode(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("requires the optional voice dependencies")
        tone = (5000 * np.sin(np.arange(24000) * 2 * np.pi * 220 / 24000)).astype("<i2")
        noise = np.random.default_rng(13).integers(-5000, 5000, 24000, dtype=np.int16)
        for pcm in (
            bytes(48000),
            tone.tobytes(),
            noise.astype("<i2").tobytes(),
            b"odd",
            bytes(21 * 48000),
        ):
            self.assertIsNone(_samples(pcm))

    def test_windows_wheel_dll_layout_is_discovered_and_scoped(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            libs = root / "pywhispercpp.libs"
            libs.mkdir()
            wheel = SimpleNamespace(
                files=["pywhispercpp.libs/whisper.dll"],
                locate_file=lambda name: root / name,
            )
            active = set()

            @contextmanager
            def add(path):
                active.add(path)
                try:
                    yield
                finally:
                    active.remove(path)

            with (
                patch(
                    "duplex.steer_verify.os",
                    SimpleNamespace(name="nt", add_dll_directory=add),
                ),
                patch("importlib.metadata.distribution", return_value=wheel),
                patch(
                    "importlib.util.find_spec",
                    return_value=SimpleNamespace(
                        origin=str(root / "_pywhispercpp.pyd")
                    ),
                ),
            ):
                with _load_dlls(_dll_dirs()):
                    self.assertEqual(active, {str(root), str(libs)})
                self.assertFalse(active)

    def test_digest_checked_local_file_required(self):
        with self.assertRaises(FileNotFoundError):
            Verifier(Path("/invalid/no-glide-model.bin"))


@unittest.skipUnless(
    os.environ.get("GLIDE_WHISPER_MODEL") and shutil.which("ffmpeg"),
    "requires GLIDE_WHISPER_MODEL and FFmpeg with Flite",
)
class RealVerifierTests(unittest.TestCase):
    def test_real_whisper_on_synthetic_questions_and_controls(self):
        from voice.test_followup import synthesize_question

        verifier = Verifier(Path(os.environ["GLIDE_WHISPER_MODEL"]))
        labels = ("Menu", "Toolbar", "Calendar", "Settings", "Downloads", "Messages")
        for phrase, expected in (
            ("where is the calendar", "Calendar"),
            ("do not show the menu", ""),
            ("show the messages and the menu", ""),
            ("where is the fridge", ""),
        ):
            with self.subTest(phrase=phrase):
                raw, target = verifier.verify(
                    synthesize_question(24000, phrase, "slt"), labels
                )
                self.assertTrue(raw)
                self.assertEqual(target, expected)


if __name__ == "__main__":
    unittest.main()
