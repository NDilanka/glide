"""Run the offline browser speech check when the local models are configured."""

import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace


class DownloadVoiceTests(unittest.TestCase):
    def test_corrected_spoken_download(self):
        speech = os.environ.get("GLIDE_VOSK_MODEL")
        question = os.environ.get("GLIDE_WHISPER_MODEL")
        if not (
            speech
            and Path(speech).is_dir()
            and question
            and Path(question).is_file()
            and shutil.which("ffmpeg")
        ):
            self.skipTest(
                "Requires GLIDE_VOSK_MODEL, GLIDE_WHISPER_MODEL and FFmpeg/Flite"
            )

        from playwright.sync_api import sync_playwright

        from .check_voice import launch, load_models, verify

        models = load_models(speech, question)
        with sync_playwright() as engine:
            browser = launch(engine, SimpleNamespace(edge=False, headless=True))
            try:
                report = verify(browser, models)
            finally:
                browser.close()
        self.assertTrue(report["manual_veto"])
        self.assertTrue(report["automatic_correction"])
        self.assertTrue(report["approved_transfer_superseded"])
        self.assertTrue(report["queue_reordered"])
        self.assertEqual(report["files_before_corrected_save"], 0)
        self.assertEqual(report["files_saved"], 1)
        self.assertTrue(report["saved_bytes_verified"])
        self.assertTrue(report["capture_closed"])


if __name__ == "__main__":
    unittest.main()
