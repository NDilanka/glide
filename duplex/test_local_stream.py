"""Run real PCM tests with GLIDE_VOSK_MODEL and an FFmpeg build with libflite."""

import json
import os
import shutil
import subprocess
import unittest

from duplex.local_stream import LocalStream, _grammar, _index, _resolve
from duplex.stream_types import Scene


class LocalIntentTests(unittest.TestCase):
    def test_ambiguous_labels_are_decodable_and_blocked(self):
        targets = _index(("The Menu", "Messages"), ("Menu",))
        self.assertIn("menu", json.loads(_grammar(targets)))
        self.assertIsNone(_resolve("show the menu", targets))
        self.assertIsNone(_resolve("show menu", targets))
        self.assertEqual(_resolve("show messages", targets), "Messages")

    def test_natural_requests_and_corrections(self):
        targets = _index(("Music Library", "Photos", "Contacts"))
        for request in (
            "find the music library",
            "glide please highlight music library",
            "can you show me the music library please",
            "where can i find the music library",
            "could you show me where the music library is",
            "where is photos actually the music library",
            "point to contacts no i mean show me the music library",
            "show photos no actually the music library",
        ):
            with self.subTest(request=request):
                self.assertEqual(_resolve(request, targets), "Music Library")

    def test_entire_request_and_unique_location_required(self):
        targets = _index(("Contacts", "Music Library", "Photos", "PHOTOS"))
        for request in (
            "music library",
            "find library",
            "i might find contacts later",
            "show the contacts and music library",
            "show contacts or photos",
            "click contacts",
            "don't show contacts",
            "never highlight contacts",
            "where is contacts actually",
            "show the calendar",
            "show the photos",
            "show contacts instead of photos",
            "find [unk] contacts",
        ):
            with self.subTest(request=request):
                self.assertIsNone(_resolve(request, targets))

    def test_read_only_request_can_name_an_action_label(self):
        targets = _index(("Open Tabs", "Send Feedback"))
        self.assertEqual(_resolve("show me the open tabs", targets), "Open Tabs")
        self.assertIsNone(_resolve("open tabs", targets))
        self.assertIsNone(_resolve("show me the menu actually open the tabs", targets))

    def test_consent_precedes_model_use(self):
        with self.assertRaises(PermissionError):
            LocalStream(None, consent=False)


@unittest.skipUnless(
    os.environ.get("GLIDE_VOSK_MODEL") and shutil.which("ffmpeg"),
    "requires GLIDE_VOSK_MODEL and FFmpeg with Flite",
)
class LocalAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vosk import Model, SetLogLevel

        SetLogLevel(-1)
        cls.model = Model(os.environ["GLIDE_VOSK_MODEL"])

    def setUp(self):
        self.stream = LocalStream(self.model, consent=True)
        self.addCleanup(self.stream.close)
        self.stream.scene(Scene(1, b"", ("Menu", "Toolbar", "Calendar", "File Menu")))

    @staticmethod
    def pcm(phrase, voice="slt"):
        return subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"flite=text={phrase}:voice={voice}",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ]
        )

    def feed(self, data, *, drain=True):
        events = []
        for i in range(0, len(data), 2400):
            self.stream.audio(data[i : i + 2400].ljust(2400, b"\0"))
            if drain:
                events.extend(self.stream.poll())
        return events

    def turn(self, phrase, *, voice="slt"):
        return self.feed(self.pcm(phrase, voice) + bytes(96000))

    def test_correction_revises_visible_preview_before_turn_end(self):
        for voice in ("slt", "awb", "rms", "kal"):
            with self.subTest(voice=voice):
                events = self.turn("show the menu actually the toolbar", voice=voice)
                highlights = [
                    (e.kind, e.text) for e in events if e.kind not in ("partial",)
                ]
                self.assertEqual(
                    highlights,
                    [
                        ("speech", ""),
                        ("preview", "Menu"),
                        ("clear", ""),
                        ("preview", "Toolbar"),
                        ("final", "Toolbar"),
                        ("end", ""),
                    ],
                )
                self.assertTrue(all(e.revision == 1 for e in events))

    def test_ambiguous_menu_does_not_preview_messages(self):
        labels = ("Toolbar", "Calendar", "Settings", "Downloads", "Messages")
        self.stream.scene(Scene(2, b"", labels, ("Menu",)))
        for voice in ("slt", "awb", "rms", "kal"):
            with self.subTest(voice=voice):
                events = self.turn("show the menu", voice=voice)
                self.assertEqual(sum(e.kind == "end" for e in events), 1)
                self.assertFalse(any(e.kind in ("preview", "final") for e in events))

    def test_find_where_and_multiword_labels(self):
        for phrase, label in (
            ("find the calendar", "Calendar"),
            ("where is the toolbar", "Toolbar"),
            ("show me where the menu is", "Menu"),
            ("highlight the file menu", "File Menu"),
        ):
            with self.subTest(phrase=phrase):
                events = self.turn(phrase)
                self.assertEqual([e.text for e in events if e.kind == "final"], [label])
                self.assertIn(label, [e.text for e in events if e.kind == "preview"])

    def test_undirected_negated_action_ambiguous_and_absent(self):
        for phrase in (
            "we talked about the menu",
            "do not show the menu",
            "click the menu",
            "show the menu and the toolbar",
            "where is the fridge",
            "find the calculator",
        ):
            with self.subTest(phrase=phrase):
                events = self.turn(phrase)
                self.assertFalse(any(e.kind == "final" for e in events))
                visible = [e.kind for e in events if e.kind in ("preview", "clear")]
                self.assertTrue(not visible or visible[-1] == "clear")

    def test_incomplete_request_bridges_pause(self):
        # Separate synthesis adds leading and trailing quiet around the inserted gap.
        data = self.pcm("show the") + bytes(24000) + self.pcm("calendar")
        events = self.feed(data + bytes(96000))
        self.assertEqual([e.text for e in events if e.kind == "final"], ["Calendar"])
        self.assertEqual(sum(e.kind == "end" for e in events), 1)

    def test_revocation_discards_partial_and_pending_output(self):
        self.feed(self.pcm("find the calendar"), drain=False)
        self.stream.interrupt()
        events = self.feed(bytes(96000))
        self.assertFalse(any(e.kind in ("preview", "final", "partial") for e in events))
        self.feed(self.pcm("show the menu"), drain=False)
        self.stream.scene(Scene(2, b"", ("Photos",)))
        events = self.feed(bytes(96000)) + self.turn("find photos")
        self.assertEqual(
            [(e.text, e.revision) for e in events if e.kind == "final"], [("Photos", 2)]
        )
        self.stream.close()
        self.stream.scene(Scene(3, b"", ("Toolbar",)))
        self.assertEqual(self.turn("show the toolbar"), [])


if __name__ == "__main__":
    unittest.main()
