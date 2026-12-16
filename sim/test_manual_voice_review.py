"""Run the real Vale voice workflow when local speech models are configured."""

import os
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace


class ValeManualVoiceTests(unittest.TestCase):
    def test_hands_free_and_done_speaking_review(self):
        vosk = os.environ.get("GLIDE_VOSK_MODEL")
        whisper = os.environ.get("GLIDE_WHISPER_MODEL")
        if (
            not vosk
            or not whisper
            or not Path(vosk).is_dir()
            or not Path(whisper).is_file()
            or not shutil.which("ffmpeg")
        ):
            self.skipTest(
                "Requires GLIDE_VOSK_MODEL, GLIDE_WHISPER_MODEL and FFmpeg/Flite"
            )

        from playwright.sync_api import sync_playwright

        from .check_manual_voice_review import launch, load_models, verify

        models = load_models(vosk, whisper)
        with sync_playwright() as engine:
            browser = launch(engine, SimpleNamespace(headless=True, edge=False))
            try:
                report = verify(browser, models)
            finally:
                browser.close()

        self.assertTrue(report["hands_free_reviewed"])
        self.assertTrue(report["no_review_during_manual_pause"])
        self.assertTrue(report["mic_off_at_done"])
        self.assertTrue(report["keyboard_done"])
        self.assertTrue(report["late_cancellation"])
        self.assertTrue(report["corrected_target"])
        self.assertTrue(report["only_coral_pinned"])
        self.assertEqual(report["clicks_before_approval"], 0)
        self.assertEqual(report["approved_clicks"], 1)
        self.assertTrue(report["files_untouched"])
        self.assertEqual(report["downloads"], 0)


if __name__ == "__main__":
    unittest.main()
