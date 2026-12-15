"""Follow-up endpoint and audio checks. Set GLIDE_VOSK_MODEL for real ASR."""

import json
import os
import shutil
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .followup import Followup


def synthesize_question(rate=16000, phrase="what is on the screen", speaker="slt"):
    """Return padded mono PCM for offline FFmpeg/Flite duplex replay."""
    return subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"flite=voice={speaker}:text={phrase}",
            "-af",
            "adelay=250,apad=pad_dur=1.5",
            "-ar",
            str(rate),
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ]
    )


def result(text, confidence=1):
    return json.dumps(
        {
            "text": text,
            "result": [{"word": word, "conf": confidence} for word in text.split()],
        }
    )


class FollowupTest(unittest.TestCase):
    def setUp(self):
        self.decoder = Mock()
        vosk = SimpleNamespace(KaldiRecognizer=lambda model, rate: self.decoder)
        self.enterContext(patch.dict(sys.modules, vosk=vosk))
        self.capture = Followup(None, 16000)
        self.block = bytes(1600)

    def test_only_first_confident_endpoint_counts(self):
        self.decoder.AcceptWaveform.side_effect = (False, True)
        self.decoder.Result.return_value = result("glide where is the menu")
        self.assertIsNone(self.capture.feed(self.block))
        self.decoder.Result.assert_not_called()
        self.assertEqual(self.capture.feed(self.block), "where is the menu")
        self.assertIsNone(self.capture.feed(self.block))
        self.assertTrue(self.capture.expired)

    def test_low_confidence_commands_and_background_speech_expire(self):
        self.decoder.AcceptWaveform.return_value = True
        for text, confidence in [
            ("what is on the screen", 0.5),
            ("glide stop", 1),
            ("can you delete the file", 1),
            ("approve the plan", 1),
            ("what is on the screen and then approve the plan", 1),
            ("she said what is on the screen", 1),
            ("", 1),
        ]:
            with self.subTest(text=text):
                self.capture.reset()
                self.decoder.Result.return_value = result(text, confidence)
                self.assertIsNone(self.capture.feed(self.block))
                self.assertTrue(self.capture.expired)

    def test_read_only_question_forms_and_imperatives(self):
        self.decoder.AcceptWaveform.return_value = True
        for phrase, allowed in (
            ("can you tell me where the header is", True),
            ("could you read these headings", True),
            ("would you explain the highlighted warning", True),
            ("did the dialog close", True),
            ("do they match", True),
            ("does that look right", True),
            ("has the spinner stopped", True),
            ("have we reached the bottom", True),
            ("can this panel scroll", True),
            ("would you click the highlighted button", False),
            ("could you read this then approve the plan", False),
            ("would you tell me the title and erase the file", False),
            ("do this now", False),
            ("have the app open the file", False),
        ):
            with self.subTest(phrase=phrase):
                self.capture.reset()
                self.decoder.Result.return_value = result(phrase)
                self.assertEqual(
                    self.capture.feed(self.block), phrase if allowed else None
                )

    def test_retry_requires_agreement_and_full_confidence(self):
        cases = [
            ("which it folder is open", "it", "which folder is open", 1, True),
            ("where is the button", "is", "where is the button", 1, True),
            ("have you read this label", "have", "can you read this label", 1, True),
            ("where is the button", "is", "where is the button", 0.6, False),
            ("where is the button", "is", "where is the menu", 1, False),
            ("which file is not open", "not", "which file is open", 1, False),
        ]
        self.decoder.AcceptWaveform.return_value = True
        for original, weak, reread, conf, accepted in cases:
            with self.subTest(original=original, reread=reread, confidence=conf):
                self.capture.reset()
                primary = json.loads(result(original))
                for word in primary["result"]:
                    if word["word"] == weak:
                        word["conf"] = 0.4
                self.decoder.Result.return_value = json.dumps(primary)
                with patch(
                    "voice.followup.slower_reading",
                    return_value=json.loads(result(reread, conf)),
                ) as retry:
                    self.assertEqual(
                        self.capture.feed(self.block), reread if accepted else None
                    )
                    retry.assert_called_once()
                self.assertTrue(self.capture.expired)
                self.assertFalse(self.capture._audio)

    def test_retry_skips_commands_and_long_captures(self):
        with patch("voice.followup.slower_reading") as retry:
            self.decoder.AcceptWaveform.return_value = True
            for phrase in (
                "glide stop",
                "she said where is my bag",
                "what time is it then delete everything",
            ):
                self.capture.reset()
                primary = json.loads(result(phrase))
                primary["result"][0]["conf"] = 0.4
                self.decoder.Result.return_value = json.dumps(primary)
                self.assertIsNone(self.capture.feed(self.block))
            self.capture.reset()
            self.decoder.AcceptWaveform.return_value = False
            self.capture.feed(bytes(4 * 16000 * 2))
            self.decoder.AcceptWaveform.return_value = True
            primary = json.loads(result("where is my bag"))
            primary["result"][1]["conf"] = 0.4
            self.decoder.Result.return_value = json.dumps(primary)
            self.assertIsNone(self.capture.feed(self.block))
            self.assertFalse(self.capture._audio)
            retry.assert_not_called()

    def test_reset_and_truncated_audio(self):
        self.decoder.AcceptWaveform.return_value = False
        for _ in range(159):
            self.assertIsNone(self.capture.feed(self.block))
        self.assertFalse(self.capture.expired)
        self.assertIsNone(self.capture.feed(self.block))
        self.assertTrue(self.capture.expired)
        self.decoder.Result.assert_not_called()
        self.capture.reset()
        self.assertFalse(self.capture.expired)
        self.assertIsNone(self.capture.feed(self.block))
        self.assertEqual(self.decoder.SetWords.call_count, 2)


@unittest.skipUnless(
    os.environ.get("GLIDE_VOSK_MODEL") and shutil.which("ffmpeg"),
    "requires GLIDE_VOSK_MODEL and FFmpeg with Flite",
)
class FollowupAudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vosk import Model, SetLogLevel

        SetLogLevel(-1)
        cls.model = Model(os.environ["GLIDE_VOSK_MODEL"])

    def test_local_transcription_and_controls(self):
        for rate in (16000, 44100):
            capture = Followup(self.model, rate)
            for phrase, speaker, expected in (
                ("what is on the screen", "slt", "what is on the screen"),
                ("Glide what is on the screen", "awb", "what is on the screen"),
                ("glide stop", "awb", None),
                ("I can take a look later", "slt", None),
            ):
                with self.subTest(rate=rate, phrase=phrase):
                    capture.reset()
                    audio = synthesize_question(rate, phrase, speaker)
                    chunk = rate // 20 * 2
                    accepted = []
                    for offset in range(0, len(audio), chunk):
                        text = capture.feed(audio[offset : offset + chunk])
                        if text is not None:
                            accepted.append(text)
                    self.assertEqual(accepted, [expected] if expected else [])
                    self.assertTrue(capture.expired)
