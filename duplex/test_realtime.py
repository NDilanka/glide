import json
import os
import threading
import unittest
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from .realtime import Preview, RealtimeReview


class RealtimeTests(unittest.TestCase):
    def setUp(self):
        self.img = Image.new("RGB", (10, 12), "white")
        self.preview = Preview.make("What color?", self.img)
        self.ws = Mock()
        self.connector = Mock(return_value=nullcontext(self.ws))
        self.stop = threading.Event()

    def run_turn(self, turn=None):
        turn = turn or RealtimeReview(self.preview, self.connector)
        return list(turn.stream("What color?", ("private OCR",), self.stop))

    def events(self, *events):
        records = [
            {"type": "session.created", "session": {"type": "realtime"}},
            {"type": "response.created", "response": {"id": "turn"}},
        ]
        self.ws.recv.side_effect = map(json.dumps, [*records, *events])

    def test_realtime_key_scoped_to_enabled_conversation(self):
        from pathlib import Path

        from glide_launcher import environment

        args = SimpleNamespace(browsers=Path("."), realtime=False)
        key = "GLIDE_OPENAI_API_KEY"
        with patch.dict(os.environ, {key: "dummy"}):
            self.assertNotIn(key, environment(args, "conversation"))
            args.realtime = True
            for panel in (None, "web", "live", "observer", "reviewed", "workbench"):
                self.assertNotIn(key, environment(args, panel))
            self.assertEqual(environment(args, "conversation")[key], "dummy")

    def test_cancelled_and_expired_before_connect(self):
        self.stop.set()
        self.assertEqual(self.run_turn(), [])
        self.stop.clear()
        with self.assertRaises(ValueError):
            self.run_turn(
                RealtimeReview(replace(self.preview, created=-100), self.connector)
            )
        self.connector.assert_not_called()

    def test_bind_to_question_and_pixels(self):
        self.assertTrue(self.preview.matches("What color?", self.img))
        self.assertFalse(self.preview.matches("What?", self.img))
        self.img.putpixel((0, 0), (0, 0, 0))
        self.assertFalse(self.preview.matches("What color?", self.img))
        self.assertFalse(self.preview.matches("What color?", None))
        turn = RealtimeReview(self.preview, self.connector)
        with self.assertRaises(ValueError):
            list(turn.stream("Changed", (), self.stop))
        with self.assertRaises(ValueError):
            self.run_turn(turn)
        self.connector.assert_not_called()

    def test_refuse_wrong_stream_tool_invalid_finish_and_truncation(self):
        for event in [
            {
                "type": "response.output_text.delta",
                "response_id": "wrong",
                "delta": "x",
            },
            {
                "type": "response.output_item.added",
                "response_id": "turn",
                "item": {"type": "function_call"},
            },
            {
                "type": "response.done",
                "response": {"id": "turn", "status": "incomplete"},
            },
            {
                "type": "response.output_text.done",
                "response_id": "turn",
                "text": "unseen",
            },
            {
                "type": "response.output_text.delta",
                "response_id": "turn",
                "delta": "a" * 4097,
            },
            {"type": "error", "error": {"message": "private"}},
        ]:
            with self.subTest(kind=event["type"]), self.assertRaises(ValueError):
                self.events(event)
                self.run_turn()

    def test_single_use_and_no_ocr_or_audio_sent(self):
        turn = RealtimeReview(self.preview, self.connector)
        self.events(
            {
                "type": "response.output_text.delta",
                "response_id": "turn",
                "delta": "white",
            },
            {
                "type": "response.output_text.done",
                "response_id": "turn",
                "text": "white",
            },
            {
                "type": "response.done",
                "response": {"id": "turn", "status": "completed"},
            },
        )
        self.assertEqual(self.run_turn(turn), ["white"])
        with self.assertRaises(ValueError):
            self.run_turn(turn)
        self.ws.send.assert_called_once()
        data = self.ws.send.call_args.args[0]
        self.assertNotIn("private OCR", data)
        self.assertNotIn("input_audio", data)
        self.assertEqual(json.loads(data)["response"]["tools"], [])

    def test_revocation_while_connecting(self):
        def welcome(**kwargs):
            self.stop.set()
            return json.dumps(
                {"type": "session.created", "session": {"type": "realtime"}}
            )

        self.ws.recv.side_effect = welcome
        with self.assertRaises(InterruptedError):
            self.run_turn()
        self.ws.send.assert_not_called()
