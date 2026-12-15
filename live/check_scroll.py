"""Verify bounded viewport navigation and one-use scroll replay in an offline fixture."""

import argparse
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from playwright.sync_api import sync_playwright

from .agent import act, open_app
from .preview import Task, trial
from .stream import SURFACE

LONG_DIRECTORY = Path(__file__).with_name("long_directory.html")
TASK = Task("Long Directory", "Open dossier Juniper", "Juniper dossier opened")


class ScrollChecks(unittest.TestCase):
    channel = None

    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(
            channel=cls.channel, args=["--disable-gpu"]
        )
        cls.addClassCleanup(cls.browser.close)

    def page(self):
        page = open_app(self.browser, LONG_DIRECTORY)
        self.addCleanup(page.context.close)
        return page

    def test_reveals_target_and_opens_exact_dossier(self):
        page = self.page()
        start = page.evaluate(SURFACE)
        self.assertNotIn("Juniper", start["view"])
        self.assertNotIn(TASK.instruction, [c["label"] for c in start["controls"]])
        moves = []

        def review(name, state):
            if name == "Scroll down":
                offset = next(
                    c["offset"] for c in state["controls"] if c["label"] == name
                )
                moves.append((state["scroll"]["top"], offset))
                self.assertIsNone(page.evaluate("localStorage.getItem('opened')"))
            else:
                self.assertIn(name, [c["label"] for c in state["controls"]])
            return True

        result = act(
            page, None, TASK.instruction, TASK.reached, threading.Event(), review
        )
        self.assertEqual(result["reason"], "observed")
        self.assertGreaterEqual(len(moves), 2)
        self.assertEqual(
            result["actions"], ["Scroll down"] * len(moves) + [TASK.instruction]
        )
        self.assertEqual(result["model_decisions"], 0)
        self.assertEqual(
            [left for left, _ in moves], [0, *(right for _, right in moves[:-1])]
        )
        self.assertTrue(all(0 < right - left <= 450 for left, right in moves))
        self.assertEqual(
            page.evaluate("JSON.parse(localStorage.getItem('opened'))"), ["Juniper"]
        )
        self.assertEqual(page.evaluate("window.scrollY"), moves[-1][1])

    def test_approved_replay_without_planner_and_one_use(self):
        preview, plan = trial(self.browser, None, TASK, threading.Event(), None)
        self.assertGreaterEqual(plan["actions"].count("Scroll down"), 2)
        replay, result = trial(
            self.browser, None, TASK, threading.Event(), None, approved=preview
        )
        self.assertEqual(replay.steps, preview.steps)
        self.assertEqual(replay.final, preview.final)
        self.assertEqual(result["actions"], plan["actions"])
        self.assertEqual(result["model_decisions"], 0)
        with self.assertRaisesRegex(ValueError, "changed or used"):
            trial(self.browser, None, TASK, threading.Event(), None, approved=preview)

    def test_replay_rejects_changed_scroll_position(self):
        page = self.page()

        def move_before_dispatch(name, state):
            page.evaluate("window.scrollTo(0, 50)")
            return True

        review = Mock(side_effect=move_before_dispatch)
        with self.assertRaisesRegex(ValueError, "View changed after approval"):
            act(
                page,
                None,
                TASK.instruction,
                TASK.reached,
                threading.Event(),
                review,
                replay=("Scroll down", TASK.instruction),
            )
        review.assert_called_once()
        self.assertEqual(page.evaluate("window.scrollY"), 50)
        self.assertIsNone(page.evaluate("localStorage.getItem('opened')"))

    def test_stop_precedes_scroll(self):
        page = self.page()
        stop = threading.Event()

        def stop_before_dispatch(name, state):
            self.assertEqual(name, "Scroll down")
            stop.set()
            return True

        with self.assertRaises(InterruptedError):
            act(page, None, TASK.instruction, TASK.reached, stop, stop_before_dispatch)
        self.assertEqual(page.evaluate("window.scrollY"), 0)
        self.assertIsNone(page.evaluate("localStorage.getItem('opened')"))

    def test_unregistered_page_never_offers_scroll(self):
        page = self.browser.new_page(offline=True)
        self.addCleanup(page.context.close)
        page.set_content(LONG_DIRECTORY.read_text(encoding="utf8"))
        planner = Mock()
        planner.poll.return_value = "Stop"
        review = Mock(return_value=True)
        result = act(
            page, planner, TASK.instruction, TASK.reached, threading.Event(), review
        )
        self.assertEqual(result["reason"], "planner stopped")
        planner.send.assert_called_once()
        self.assertNotIn("Scroll down", planner.send.call_args.args[0]["options"])
        review.assert_not_called()
        self.assertEqual(page.evaluate("window.scrollY"), 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--edge", action="store_true", help="Run in installed Microsoft Edge"
    )
    args = parser.parse_args()
    ScrollChecks.channel = "msedge" if args.edge else None
    unittest.main(argv=[__file__], verbosity=2)
