"""Pixel corroboration using screenshots from the live offline browser."""

import os
import unittest
from pathlib import Path

from live.agent import open_app
from live.stream import SURFACE
from live.vision import Vision


class LiveVisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            raise unittest.SkipTest(
                "Set GLIDE_TESSDATA to the installed English tessdata directory"
            )
        from playwright.sync_api import sync_playwright

        cls.tessdata = tessdata
        cls.vision = Vision(tessdata)
        cls.addClassCleanup(cls.vision.close)
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        channel = os.environ.get("GLIDE_TEST_BROWSER_CHANNEL")
        cls.browser = playwright.chromium.launch(channel=channel)
        cls.addClassCleanup(cls.browser.close)

    def open(self, seed=1):
        page = open_app(self.browser, seed=seed)
        self.addCleanup(page.context.close)
        return page

    def capture(self, page):
        return page.screenshot(type="png", scale="css"), page.evaluate(SURFACE)[
            "controls"
        ]

    def control(self, controls, label, *, rendered_text=True):
        matches = [
            c for c in controls if c["label"] == label and c["text"] is rendered_text
        ]
        self.assertEqual(len(matches), 1, [c["label"] for c in controls])
        return matches[0]

    def test_files_proposal_matches_label_and_rejects_alternate_row(self):
        for seed in (0, 2):
            with self.subTest(seed=seed):
                page = self.open(seed)
                png, controls = self.capture(page)
                self.assertTrue(
                    self.vision.verify(png, self.control(controls, "Files"))
                )
                self.assertFalse(
                    self.vision.verify(
                        png, self.control(controls, "Files", rendered_text=False)
                    )
                )
                page.get_by_role("button", name="Files", exact=True).first.click()
                png, controls = self.capture(page)
                self.assertTrue(
                    self.vision.verify(png, self.control(controls, "Reports"))
                )
                page.get_by_role("button", name="Reports").first.click()
                page.get_by_role("button", name="Atlas").first.click()
                png, controls = self.capture(page)
                atlas = self.control(controls, "Atlas")
                cedar = self.control(controls, "Cedar")
                archive = self.control(controls, "Archive")
                for control in (atlas, cedar, archive):
                    self.assertTrue(self.vision.verify(png, control), control)
                self.assertFalse(self.vision.verify(png, dict(atlas, box=cedar["box"])))
                self.assertFalse(self.vision.verify(png, dict(archive, label="Arc")))

    def test_notes_rejects_stale_action_after_pin_state_changes(self):
        page = self.open()
        page.get_by_role("button", name="Notes", exact=True).first.click()
        page.get_by_role("button", name="Coral").first.click()
        png, controls = self.capture(page)
        pin = self.control(controls, "Pin")
        for control in (
            pin,
            self.control(controls, "Coral"),
            self.control(controls, "Fern"),
        ):
            self.assertTrue(self.vision.verify(png, control), control)
        self.assertFalse(self.vision.verify(png, dict(pin, label="Unpin")))
        page.get_by_role("button", name="Pin", exact=True).click()
        png, controls = self.capture(page)
        unpin = self.control(controls, "Unpin")
        self.assertTrue(self.vision.verify(png, unpin))
        self.assertFalse(self.vision.verify(png, pin))
        self.assertFalse(self.vision.verify(png, dict(unpin, label="Pin")))

    def test_browser_matches_card_and_save_but_rejects_subtitle_and_wrong_box(self):
        page = self.open(3)
        page.get_by_role("button", name="Browser", exact=True).first.click()
        png, controls = self.capture(page)
        lemon = self.control(controls, "Lemon")
        basil = self.control(controls, "Basil")
        self.assertTrue(self.vision.verify(png, lemon))
        self.assertTrue(self.vision.verify(png, basil))
        self.assertFalse(self.vision.verify(png, dict(lemon, label="Orchard survey")))
        self.assertFalse(self.vision.verify(png, dict(lemon, box=basil["box"])))
        page.get_by_role("button", name="Lemon").first.click()
        page.get_by_role("button", name="Save", exact=True).wait_for()
        png, controls = self.capture(page)
        save = self.control(controls, "Save")
        self.assertTrue(self.vision.verify(png, save))
        self.assertFalse(self.vision.verify(png, dict(save, label="Download")))

    def test_mixed_buttons_reject_prefixes_and_inconsistent_accessibility_label(self):
        page = self.open()
        page.evaluate("""() => {
          const panel = document.createElement('div');
          panel.style = 'position: fixed; left: 225px; top: 110px; z-index: 9999; display: flex; gap: 12px; padding: 12px; background: white';
          for (const [label, text] of [['Save','Save'], ['Save as','Save as'],
                                      ['Apply filter','Apply filter'], ['Approve','Reject']]) {
            const button = document.createElement('button');
            button.style = 'min-width: 120px; height: 45px; padding: 5px 14px; background: #eee; color: black; font: bold 19px Arial, sans-serif';
            button.setAttribute('aria-label', label);
            button.textContent = text;
            panel.append(button);
          }
          document.body.append(panel);
        }""")
        png, controls = self.capture(page)
        save_as = self.control(controls, "Save as")
        apply_filter = self.control(controls, "Apply filter")
        for control in (self.control(controls, "Save"), save_as, apply_filter):
            self.assertTrue(self.vision.verify(png, control), control)
        self.assertFalse(self.vision.verify(png, dict(save_as, label="Save")))
        self.assertFalse(self.vision.verify(png, dict(apply_filter, label="Filter")))
        self.assertFalse(self.vision.verify(png, self.control(controls, "Approve")))

    def test_malformed_pixels_and_geometry_abstain_and_close_is_idempotent(self):
        page = self.open()
        png, controls = self.capture(page)
        files = self.control(controls, "Files")
        self.assertFalse(self.vision.verify(b"invalid PNG", files))
        self.assertFalse(self.vision.verify(png, dict(files, box=[810, 550, 120, 80])))
        self.assertFalse(
            self.vision.verify(png, dict(files, box=[float("nan"), 10, 10, 10]))
        )
        self.assertFalse(self.vision.verify(png, dict(files, box=[True, 10, 10, 10])))
        self.assertFalse(self.vision.verify(png, dict(files, kind="invalid")))
        closed = Vision(self.tessdata)
        closed.close()
        closed.close()
        self.assertFalse(closed.verify(png, files))


if __name__ == "__main__":
    unittest.main()
