"""Focused checks for the proposal, approval, and execution boundaries."""

import unittest
from copy import deepcopy
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from unittest.mock import Mock, patch

import panel
import planner
import runtime_host

from sim import goals

ARCHIVE = {"verb": "archive", "target": "atlas"}
PIN = {"verb": "pin", "target": "coral"}
WRITE = {"verb": "write", "text": "Meeting at noon."}


class PlannerBoundaryTests(unittest.TestCase):
    def test_deferred_or_negative_state_requests_do_not_propose_actions(self):
        for text, label in (
            ("Hold off on archiving Atlas.", "archive"),
            ("Please wait before pinning Coral.", "pin"),
            ("Pin Coral later.", "pin"),
            ("Please leave Quartz unpinned.", "pin"),
            ("Keep Cedar out of the archive.", "archive"),
        ):
            with self.subTest(text=text):
                reply = planner.decide(text, Mock(**{"infer.return_value": label}))
                self.assertEqual(reply["actions"], [])
                self.assertTrue(reply["clarify"])

    def test_information_requests_do_not_propose_actions(self):
        for text, label in (
            ("Has Cedar been archived?", "archive"),
            ("Is Basil an online report?", "download"),
            ("Have we saved Lemon yet?", "download"),
            ("Can I download Basil?", "download"),
            ("Please confirm that Lemon has been downloaded.", "download"),
            ("Open Atlas so I can read it.", "archive"),
        ):
            with self.subTest(text=text):
                reply = planner.decide(text, Mock(**{"infer.return_value": label}))
                self.assertEqual(reply["actions"], [])

    def test_polite_action_question_still_proposes_requested_action(self):
        model = Mock(**{"infer.return_value": "archive"})
        self.assertEqual(planner.plan("Could you archive Atlas?", model), [ARCHIVE])

    def test_negated_second_clause_discards_entire_plan(self):
        model = Mock(**{"infer.return_value": "pin"})
        result = planner.decide("Pin Coral, then do not archive Atlas.", model)
        self.assertEqual(result["actions"], [])

    def test_quoted_document_body_stays_literal(self):
        model = Mock(**{"infer.return_value": "write"})
        text = "Hold off on archiving Atlas, then pin Fern."
        self.assertEqual(
            planner.plan(f"Write “{text}” in a new Writer document.", model),
            [{"verb": "write", "text": text}],
        )
        model.infer.assert_called_once()
        self.assertNotIn(text, model.infer.call_args.args[1])

    def test_print_request_is_not_a_write_request(self):
        model = Mock(**{"infer.return_value": "write"})
        reply = planner.decide(
            "Print a new document with “Agenda.” as the complete text.", model
        )
        self.assertEqual(reply["actions"], [])

    def test_quoted_sheet_label_keeps_internal_conjunction(self):
        model = Mock(**{"infer.return_value": "sheet"})
        result = planner.decide(
            "Make an Item/Value sheet with “Research and Development” = 12 and Sales = 7.",
            model,
        )
        self.assertEqual(
            result["actions"],
            [
                {
                    "verb": "sheet",
                    "items": [["Research and Development", 12], ["Sales", 7]],
                }
            ],
        )


class HostBoundaryTests(unittest.TestCase):
    def test_malformed_planner_reply_is_refused(self):
        for response in (
            {"actions": [ARCHIVE]},
            {"actions": [ARCHIVE], "clarify": "Which file?"},
            {"actions": [ARCHIVE, ARCHIVE], "clarify": None},
            {"actions": [{"verb": "pin", "target": "atlas"}], "clarify": None},
            {
                "actions": [{"verb": "sheet", "items": [["Count", True]]}],
                "clarify": None,
            },
        ):
            with (
                self.subTest(response=response),
                patch.object(runtime_host, "_child", return_value=response),
                self.assertRaises(planner.Refuse),
            ):
                runtime_host.propose(
                    "Archive Atlas.", Path("model"), Path("python"), Event()
                )

    def test_invalid_tail_is_refused_before_dispatching_valid_first_step(self):
        actions = [WRITE, {"verb": "download", "target": "coral"}]
        with (
            patch.object(runtime_host, "_office") as office,
            patch.object(runtime_host, "sync_playwright") as playwright,
            self.assertRaises(planner.Refuse),
        ):
            runtime_host.execute_plan(
                actions, warm_ocr=None, edge=False, stop=Event(), output_dir=None
            )
        office.assert_not_called()
        playwright.assert_not_called()

    def test_stop_discards_late_planner_response(self):
        stop = Event()

        def complete_after_stop(*args):
            stop.set()
            return {"actions": [ARCHIVE], "clarify": None}

        with (
            patch.object(runtime_host, "_child", side_effect=complete_after_stop),
            self.assertRaises(InterruptedError),
        ):
            runtime_host.propose("Archive Atlas.", Path("model"), Path("python"), stop)

    def test_stop_after_committed_action_prevents_next_application_from_starting(self):
        stop = Event()
        receipt = {"app": "writer", "errors": [], "verified": True}

        def finish_first_action(action, cancel, output):
            self.assertEqual(action, WRITE)
            cancel.set()
            return receipt

        with (
            patch.object(
                runtime_host, "_office", side_effect=finish_first_action
            ) as office,
            patch.object(runtime_host, "sync_playwright") as playwright,
        ):
            result = runtime_host.execute_plan(
                [WRITE, PIN], warm_ocr=None, edge=False, stop=stop, output_dir=None
            )
        self.assertEqual(result, [receipt])
        office.assert_called_once()
        playwright.assert_not_called()


class PanelBoundaryTests(unittest.TestCase):
    def test_changed_instruction_cannot_run_stale_approval(self):
        ui = panel.Panel.__new__(panel.Panel)
        ui.job, ui.closing = None, False
        ui.actions, ui.planned_text = [ARCHIVE], "Archive Atlas."
        ui.input = Mock(**{"get.return_value": "Pin Coral."})
        ui.status, ui.show, ui.start, ui.update_controls = (Mock() for _ in range(4))
        ui.run()
        self.assertIsNone(ui.actions)
        ui.start.assert_not_called()

    def test_stop_prevents_late_proposal_from_being_displayed(self):
        ui = panel.Panel.__new__(panel.Panel)
        stop = Event()
        ui.job, ui.closing = ("plan", stop), False
        ui.messages = SimpleQueue()
        ui.messages.put(
            (("Archive Atlas.", {"actions": [ARCHIVE], "clarify": None}), None)
        )
        ui.root, ui.status, ui.show, ui.show_plan, ui.update_controls = (
            Mock() for _ in range(5)
        )
        ui.stop()
        ui.poll()
        self.assertTrue(stop.is_set())
        self.assertIsNone(ui.job)
        ui.show_plan.assert_not_called()


class GoalIdentityTests(unittest.TestCase):
    def test_correct_effect_with_wrong_application_click_is_unverified(self):
        before = {
            "seed": 0,
            "clicks": [],
            "focus": None,
            "notes": [{"id": "coral", "pinned": False}],
            "windows": {"notes": {"open": False, "minimized": False}},
            "downloads": [],
        }
        after = deepcopy(before)
        after["focus"] = "notes"
        after["notes"][0]["pinned"] = True
        after["windows"]["notes"]["open"] = True
        events = ["launch-notes", "note-coral", "pin-note"]
        after["clicks"] = [
            {"target": target, "app": "notes", "x": index, "y": index}
            for index, target in enumerate(events)
        ]
        steps = [
            {
                "outcome": "delivered",
                "recaptures": 1,
                "calls": [
                    {"status": "match", "confidence": 95, "point": [index, index]}
                ],
            }
            for index in range(len(events))
        ]
        args = ("pin", "coral", "notes", events, 0, before, after, [], steps)
        self.assertEqual(goals._verify(*args), [])
        after["clicks"][-1]["app"] = "files"
        self.assertEqual(goals._verify(*args), ["events"])


if __name__ == "__main__":
    unittest.main()
