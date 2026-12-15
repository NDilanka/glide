"""Checks at the local review and dispatch boundary, independent of the model."""

import threading
import unittest
from unittest.mock import Mock

from .agent import act, options
from .preview import Preview, Task
from .stream import Stream


class ReviewTests(unittest.TestCase):
    def test_changed_task_burns_authorization(self):
        task = Task("Desktop", "Pin Fern", "Unpin")
        approval = Preview(task, (), "")
        with self.assertRaises(ValueError):
            approval.consume(Task("Desktop", "Pin Coral", "Unpin"))
        with self.assertRaises(ValueError):
            approval.consume(task)

    def test_only_one_racing_consumer(self):
        task = Task("Directory", "Select Logistics", "Logistics")
        approval = Preview(task, (), "")
        gate = threading.Barrier(8)
        results = []

        def consume():
            gate.wait()
            try:
                approval.consume(task)
            except ValueError:
                return
            results.append(True)

        workers = [threading.Thread(target=consume) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(3)
        self.assertEqual(results, [True])

    def test_no_ambiguous_text_actions_or_unrequested_inputs(self):
        item = {"kind": "click", "label": "Archive", "text": True}
        other = {"kind": "fill", "label": "Name", "value": "", "text": False}
        state = {"controls": [item, item, other]}
        self.assertEqual(options(state, "Archive", []), {})
        self.assertEqual(
            options(state, 'Type "Rae" into Name', []),
            {"Type Rae into Name": (2, "Rae")},
        )

    def test_screen_change_then_return_drops_delayed_response(self):
        page = Mock()
        page.evaluate.return_value = {"controls": []}
        page.screenshot.side_effect = [b"first", b"second", b"first"]
        stream = Stream(page, threading.Event())
        stream.capture()
        planner = Mock()
        planner.poll.side_effect = [None, "Apply"]
        self.assertIsNone(stream.predict(planner, {}))
        self.assertEqual(stream.discards, 1)
        self.assertEqual(stream.changes, 2)

    def test_stop_during_ocr_vetoes_action(self):
        stop = threading.Event()
        page = Mock()
        page.screenshot.return_value = b"frame"
        page.evaluate.return_value = {"controls": [{"label": "OK"}]}
        vision = Mock()
        vision.verify.side_effect = lambda *_: stop.set() or True
        stream = Stream(page, stop, vision)
        state = stream.capture()
        with self.assertRaises(InterruptedError):
            stream.commit(state, 0, None)
        self.assertTrue(
            all(len(call.args) == 1 for call in page.evaluate.call_args_list)
        )

    def test_reject_unobserved_model_proposal(self):
        page = Mock()
        page.screenshot.return_value = b"frame"
        page.evaluate.return_value = {
            "view": "Title",
            "controls": [{"kind": "click", "label": "Menu", "text": True}],
        }
        model = Mock()
        model.poll.return_value = "Unknown"
        review = Mock()
        with self.assertRaises(ValueError):
            act(
                page, model, "Open settings", lambda _: False, threading.Event(), review
            )
        review.assert_not_called()
