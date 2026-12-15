"""Check cross-viewport ambiguity at review and dispatch in the offline directory."""

import threading
import unittest
from unittest.mock import Mock

from playwright.sync_api import sync_playwright

from .agent import act, open_app
from .preview import APPS
from .stream import SURFACE

ACTION = "Open dossier Alder"


class CrossViewportChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(args=["--disable-gpu"])
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = open_app(self.browser, APPS["Long Directory"])
        self.addCleanup(self.page.context.close)

    def add_duplicate(self):
        self.page.locator("ol button").last.evaluate(
            "(node, label) => node.textContent = label", ACTION
        )

    def test_offscreen_duplicate_prevents_review(self):
        self.add_duplicate()
        review = Mock(return_value=True)
        result = act(
            self.page, None, ACTION, lambda _: False, threading.Event(), review
        )
        self.assertEqual(result["reason"], "ambiguous control")
        self.assertEqual(result["actions"], [])
        review.assert_not_called()
        self.assertIsNone(self.page.evaluate("localStorage.getItem('opened')"))

    def test_offscreen_duplicate_appearing_at_review_vetoes_replay(self):
        def introduce_duplicate(name, state):
            self.assertEqual(name, ACTION)
            self.add_duplicate()
            # The offscreen mutation leaves the viewport observation unchanged.
            self.assertEqual(self.page.evaluate(SURFACE), state)
            return True

        review = Mock(side_effect=introduce_duplicate)
        with self.assertRaisesRegex(ValueError, "View changed after approval"):
            act(
                self.page, None, ACTION, lambda _: False, threading.Event(), review,
                replay=(ACTION,),
            )
        review.assert_called_once()
        self.assertIsNone(self.page.evaluate("localStorage.getItem('opened')"))

    def test_same_named_icon_shortcut_preserves_unique_text_action(self):
        self.page.locator("ol button").last.evaluate(
            """(node, label) => {
              node.textContent = '';
              node.setAttribute('aria-label', label);
            }""",
            ACTION,
        )
        review = Mock(return_value=True)
        result = act(
            self.page, None, ACTION, lambda s: "Alder dossier opened" in s["view"],
            threading.Event(), review,
        )
        self.assertEqual(result["reason"], "observed")
        self.assertEqual(result["actions"], [ACTION])
        review.assert_called_once()
        self.assertEqual(self.page.evaluate("JSON.parse(localStorage.opened)"), ["Alder"])
