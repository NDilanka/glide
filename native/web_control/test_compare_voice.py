"""Review expiry and sharing behavior, using a fake clock with no microphone."""

import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "Install the browser test dependencies")
class LocalReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def show(self, seconds, private=False):
        from .compare_voice import _LAYOUT, _RESULTS
        from .driver import HERE

        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.clock.install()
        page.set_content((HERE / "shell.html").read_text(encoding="utf-8"))
        page.evaluate(_LAYOUT, ["Practice", 6.5])
        page.clock.fast_forward(240_000)
        page.evaluate(_RESULTS, [[["sample", "example"]] * 6, private, seconds])
        self.assertEqual(page.locator("table tr").count(), 6)
        return page

    def test_past_old_review_deadline_and_before_new_expiry(self):
        from .compare_voice import REVIEW_SECONDS

        page = self.show(REVIEW_SECONDS)
        page.clock.fast_forward(240_000)
        page.evaluate("document.getElementById('share-words').click()")
        self.assertFalse(page.evaluate("!!window.shareApproved"))
        page.click("#share-words")
        self.assertTrue(page.evaluate("!!window.shareApproved"))

    def test_deadline_blocks_share(self):
        page = self.show(213)
        page.clock.fast_forward(214_000)
        page.click("#share-words")
        self.assertTrue(page.evaluate("finishCheck"))
        self.assertFalse(page.evaluate("!!window.shareApproved"))

    def test_discard_and_private(self):
        page = self.show(310)
        page.click("#stop")
        page.click("#share-words")
        self.assertFalse(page.evaluate("!!window.shareApproved"))
        private = self.show(300, private=True)
        self.assertEqual(private.locator("#share-words").count(), 0)
        private.keyboard.press("Escape")
        self.assertTrue(private.evaluate("finishCheck"))
