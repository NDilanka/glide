"""Exercise stale-plan recovery in the offline Directory with a timed planner stub."""

import argparse
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from playwright.sync_api import sync_playwright

from .agent import MAX_RECOVERY_ATTEMPTS, act, open_app

DIRECTORY = Path(__file__).with_name("dispatch.html")
TASK = 'Open the area for employees and add member "Rae" to Design'
EXPECTED = "Rae joined Design"


class DelayedPlanner:
    def __init__(self, replies, during_inference):
        self.requests = []
        self.replies = iter(replies)
        self.during_inference = during_inference
        self.pending = False

    def send(self, request):
        self.requests.append(request)
        self.pending = True

    def poll(self):
        if self.pending:
            self.pending = False
            self.during_inference(len(self.requests))
            # Let Stream take at least one browser sample while this is pending.
            return None
        return next(self.replies)


class RecoveryChecks(unittest.TestCase):
    channel = None

    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(
            channel=cls.channel, args=["--disable-gpu"]
        )
        cls.addClassCleanup(cls.browser.close)

    def page(self, disposable=True):
        if disposable:
            page = open_app(self.browser, DIRECTORY)
        else:
            page = self.browser.new_page(offline=True)
            page.set_content(DIRECTORY.read_text(encoding="utf8"))
        self.addCleanup(page.context.close)
        page.evaluate("""() => {
          window.clicks = [];
          document.addEventListener('click', event => {
            const button = event.target.closest('button');
            if (button) window.clicks.push(button.getAttribute('aria-label') || button.textContent);
          });
        }""")
        return page

    def test_changed_control_gets_fresh_proposal_and_review(self):
        page = self.page()

        def change_staff(attempt):
            if attempt == 1:
                page.evaluate("""() => {
                  document.querySelector('nav button:nth-child(2)').setAttribute('aria-label', 'People');
                  document.querySelector('h1').textContent = 'People directory';
                }""")

        model = DelayedPlanner(["Staff", "People"], change_staff)
        review = Mock(return_value=True)
        result = act(
            page,
            model,
            TASK,
            lambda s: EXPECTED in s["view"],
            threading.Event(),
            review,
        )
        wanted = [
            "People",
            "Type Rae into Full name",
            "Select Design in Group",
            "Add member",
        ]
        self.assertEqual(result["reason"], "observed")
        self.assertEqual(result["actions"], wanted)
        self.assertEqual(result["discarded"], 1)
        self.assertEqual(result["recovery_attempts"], 1)
        self.assertGreaterEqual(result["while_planning"], 2)
        self.assertIn("Staff", model.requests[0]["options"])
        self.assertNotIn("Staff", model.requests[1]["options"])
        self.assertIn("People", model.requests[1]["options"])
        self.assertIn("People directory", model.requests[1]["visible text"])
        self.assertEqual([call.args[0] for call in review.call_args_list], wanted)
        self.assertEqual(page.evaluate("window.clicks"), ["People", "Add member"])
        self.assertEqual(
            page.evaluate("JSON.parse(localStorage.getItem('member'))"),
            {"name": "Rae", "group": "Design"},
        )

    def test_persistent_pixel_churn_exhausts_disposable_budget(self):
        page = self.page()

        def change_color(attempt):
            page.evaluate(
                "color => document.body.style.backgroundColor = color",
                "#cadfd9" if attempt % 2 else "#f8dac2",
            )

        limit = MAX_RECOVERY_ATTEMPTS
        model = DelayedPlanner(["Staff"] * (limit + 1), change_color)
        review = Mock(return_value=True)
        result = act(
            page,
            model,
            TASK,
            lambda s: EXPECTED in s["view"],
            threading.Event(),
            review,
        )
        self.assertEqual(
            result["reason"], "The preview stopped after repeated view changes."
        )
        self.assertEqual(result["recovery_attempts"], limit)
        self.assertEqual(result["discarded"], limit + 1)
        self.assertEqual(len(model.requests), limit + 1)
        self.assertEqual(result["actions"], [])
        review.assert_not_called()
        self.assertEqual(page.evaluate("window.clicks"), [])
        self.assertIsNone(page.evaluate("localStorage.getItem('member')"))

    def test_unregistered_page_refuses_first_stale_decision(self):
        page = self.page(disposable=False)
        model = DelayedPlanner(
            ["Staff"],
            lambda _: page.evaluate("document.body.style.backgroundColor = '#cadfd9'"),
        )
        review = Mock(return_value=True)
        result = act(page, model, TASK, lambda _: False, threading.Event(), review)
        self.assertEqual(result["reason"], "The view changed.")
        self.assertEqual(result["recovery_attempts"], 0)
        self.assertEqual(result["discarded"], 1)
        self.assertEqual(len(model.requests), 1)
        review.assert_not_called()
        self.assertEqual(page.evaluate("window.clicks"), [])

    def test_review_after_change_does_not_reuse_previous_approval(self):
        page = self.page()
        review = Mock(return_value=True)

        def change_after_staff(name, state):
            if name == "Type Rae into Full name":
                page.evaluate(
                    "document.querySelector('h1').textContent = 'Directory refreshed'"
                )
            return True

        review.side_effect = change_after_staff
        result = act(
            page,
            None,
            'Open Staff and add member "Rae" to Design',
            lambda s: EXPECTED in s["view"],
            threading.Event(),
            review,
        )
        typed = [
            call.args[1]["view"]
            for call in review.call_args_list
            if call.args[0] == "Type Rae into Full name"
        ]
        self.assertEqual(len(typed), 2)
        self.assertIn("Team directory", typed[0])
        self.assertIn("Directory refreshed", typed[1])
        self.assertEqual(result["recovery_attempts"], 1)
        self.assertEqual(
            result["actions"],
            [
                "Staff",
                "Type Rae into Full name",
                "Select Design in Group",
                "Add member",
            ],
        )
        self.assertEqual(page.evaluate("window.clicks"), ["Staff", "Add member"])

    def test_replay_rejects_view_change_at_dispatch(self):
        page = self.page()
        model = Mock()

        def change_at_review(*_):
            page.evaluate("document.body.style.filter = 'invert(1)'")
            return True

        review = Mock(side_effect=change_at_review)
        with self.assertRaisesRegex(ValueError, "View changed after approval"):
            act(
                page,
                model,
                "Open Staff",
                lambda _: False,
                threading.Event(),
                review,
                replay=("Staff",),
            )
        review.assert_called_once()
        model.send.assert_not_called()
        self.assertEqual(page.evaluate("window.clicks"), [])

    def test_stop_during_inference_wins_over_recovery(self):
        page = self.page()
        stop = threading.Event()

        def change_and_stop(attempt):
            page.evaluate("document.body.style.filter = 'invert(1)'")
            stop.set()

        model = DelayedPlanner(["Staff"], change_and_stop)
        review = Mock(return_value=True)
        with self.assertRaises(InterruptedError):
            act(page, model, TASK, lambda _: False, stop, review)
        self.assertEqual(len(model.requests), 1)
        review.assert_not_called()
        self.assertEqual(page.evaluate("window.clicks"), [])

    def test_stop_during_review_wins_over_decline(self):
        page = self.page()
        stop = threading.Event()

        def decline_after_stop(*_):
            stop.set()
            return False

        with self.assertRaises(InterruptedError):
            act(page, None, "Open Staff", lambda _: False, stop, decline_after_stop)
        self.assertEqual(page.evaluate("window.clicks"), [])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--edge", action="store_true", help="Run in installed Microsoft Edge"
    )
    args = parser.parse_args()
    RecoveryChecks.channel = "msedge" if args.edge else None
    unittest.main(argv=[__file__], verbosity=2)
