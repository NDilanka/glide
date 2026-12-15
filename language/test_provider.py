"""The chat transport and planner boundaries, with optional real model smoke tests."""

import json
import os
import socket
import threading
import time
import unittest
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

from planner import LocalModel, decide
from provider import OpenAIChatModel, Refuse, TransportUnavailable


def _chunk(delta, finish=None, index=0):
    payload = {"choices": [{"index": index, "delta": delta, "finish_reason": finish}]}
    return b"data: " + json.dumps(payload).encode("ascii") + b"\r\n\r\n"


_DONE = b"data: [DONE]\r\n\r\n"
_STOP = _chunk({}, "stop")
_OBJECT_GRAMMAR = 'root ::= "{\\"step\\":\\"archive\\"}"'


def _stream(text):
    return _chunk({"role": "assistant"}) + _chunk({"content": text}) + _STOP + _DONE


@contextmanager
def _server(body=b"", *, status=200, headers=None, respond=None, raw=False):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, payload))
            if not raw:
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream")
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
            with suppress(OSError):
                if respond:
                    respond(self)
                else:
                    self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.01,), daemon=True
        )
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            thread.join()


class ChatProviderTests(unittest.TestCase):
    def test_connection_failure_can_be_reported_to_the_supervisor(self):
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{unavailable.getsockname()[1]}/v1"
            model = OpenAIChatModel(url, "test")
            with self.assertRaises(TransportUnavailable):
                decide("Archive Atlas.", model, raise_unavailable=True)
            self.assertEqual(decide("Archive Atlas.", model)["actions"], [])
            self.assertEqual(decide("Stop.", model, raise_unavailable=True)["actions"], [])
            self.assertEqual(
                decide(
                    "Archive Atlas, then do not pin Coral.", model, raise_unavailable=True
                )["actions"],
                [],
            )

    def test_response_bytes_preclude_fallback_even_if_headers_never_finish(self):
        def stall(handler):
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Ty")
            handler.wfile.flush()
            handler.connection.settimeout(1)
            handler.rfile.read(1)

        with _server(respond=stall, raw=True) as (url, requests):
            result = decide(
                "Archive Atlas.", OpenAIChatModel(url, "test", timeout=0.2),
                raise_unavailable=True,
            )
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["actions"], [])
        self.assertTrue(result["clarify"])

    def test_http_errors_and_prior_model_output_preclude_fallback(self):
        for status, reply in (
            (503, b""),
            (401, b""),
            (200, _stream("reject")),
            (200, _stream("archive then delete")),
            (200, _chunk({"content": "archive"})),
        ):
            with (
                self.subTest(status=status, reply=reply),
                _server(reply, status=status) as (url, requests),
            ):
                result = decide(
                    "Archive Atlas.", OpenAIChatModel(url, "test"), raise_unavailable=True
                )
            self.assertEqual(len(requests), 1)
            self.assertEqual(result["actions"], [])
        model = Mock()
        model.infer.side_effect = ["archive", TransportUnavailable("disconnected")]
        result = decide("Archive Atlas, then pin Coral.", model, raise_unavailable=True)
        self.assertEqual(model.infer.call_count, 2)
        self.assertEqual(result, {"actions": [], "clarify": "disconnected"})

    def test_text_stream_builds_an_ordinary_locally_validated_plan(self):
        with _server(_stream("archive")) as (url, requests):
            result = decide("Archive Atlas.", OpenAIChatModel(url, "test"))
        self.assertEqual(
            result,
            {"actions": [{"verb": "archive", "target": "atlas"}], "clarify": None},
        )
        [(path, payload)] = requests
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(payload["model"], "test")
        self.assertIs(payload["stream"], True)
        self.assertEqual(
            payload["messages"][1], {"role": "user", "content": "Archive Atlas."}
        )
        self.assertNotIn("tools", payload)

    def test_json_stream_combines_text_chunks_before_decoding(self):
        data = (
            b": keepalive\r\n\r\n"
            + _chunk({"content": '{"step":'})
            + _chunk({"content": '"archive"}'})
            + _STOP
            + b'data: {"choices":[],"usage":{"total_tokens":16}}\r\n\r\n'
            + _DONE
        )
        with _server(data) as (url, requests):
            model = OpenAIChatModel(url, "test")
            reply = model.generate_json(
                "Choose a step.", "Observed an Archive button.", grammar=_OBJECT_GRAMMAR
            )
        self.assertEqual(reply, {"step": "archive"})
        self.assertEqual(requests[0][1]["response_format"], {"type": "json_object"})

    def test_provider_cannot_select_a_different_or_unrequested_action(self):
        for instruction, response in (
            ("Pin Coral.", "archive"),
            ("Archive Coral.", "archive"),
            ("Atlas is my favorite.", "archive"),
            ("Atlas belongs to a large archive.", "archive"),
            (
                "Write a new document about the Atlas archive: meeting at noon.",
                "archive",
            ),
            ("Archive the Atlas document: meeting at noon.", "write"),
            ("Print a new document with “Agenda.”", "write"),
            ("Archive Atlas.", '{"verb":"archive","target":"delta"}'),
            ("Archive Atlas.", "archive then delete"),
        ):
            with (
                self.subTest(instruction=instruction, response=response),
                _server(_stream(response)) as (url, _),
            ):
                result = decide(instruction, OpenAIChatModel(url, "test"))
                self.assertEqual(result["actions"], [])
                self.assertIsInstance(result["clarify"], str)

    def test_rejects_partial_and_non_text_streams(self):
        for data in (
            _chunk({"content": "archive"}),
            _chunk({"content": "archive"}) + _STOP,
            _chunk({"content": "archive"}) + _DONE,
            _chunk({"content": "archive"}, "length") + _DONE,
            _chunk({"tool_calls": [{"id": "try-execution"}]}, "tool_calls") + _DONE,
            _chunk({"content": "archive"}, index=1) + _STOP + _DONE,
            _chunk({"content": "a" * 17000}) + _STOP + _DONE,
            b'data: {"choices":[],"choices":[]}\n\n' + _DONE,
            b'data: {"error":{"message":"secret sentinel"}}\n\n' + _DONE,
        ):
            with self.subTest(data=data[:120]), _server(data) as (url, _):
                reply = decide("Archive Atlas.", OpenAIChatModel(url, "test"))
                self.assertEqual(reply["actions"], [])
                self.assertNotIn("secret sentinel", reply["clarify"])

    def test_strict_json_rejects_ambiguous_or_unstructured_model_text(self):
        for value in (
            '{"step":"archive","step":"remove"}',
            '{"x":NaN}',
            '{"x":1e999}',
            "[]",
            "{} {}",
            "```json\n{}\n```",
        ):
            with (
                self.subTest(value=value),
                _server(_stream(value)) as (url, _),
                self.assertRaises(Refuse),
            ):
                OpenAIChatModel(url, "test").generate_json(
                    "Choose.", "Text.", grammar=_OBJECT_GRAMMAR
                )

    def test_cancellation_closes_a_stalled_stream_and_discards_the_partial_reply(self):
        stop = threading.Event()
        disconnected = threading.Event()

        def stall(handler):
            handler.wfile.write(_chunk({"content": "archive"}))
            handler.wfile.flush()
            handler.connection.settimeout(2)
            stop.set()
            if handler.rfile.read(1) == b"":
                disconnected.set()

        with _server(respond=stall) as (url, _):
            with self.assertRaises(InterruptedError):
                decide(
                    "Archive Atlas.", OpenAIChatModel(url, "test"), stop=stop, raise_unavailable=True
                )
            self.assertTrue(disconnected.wait(2))

    def test_total_deadline_covers_a_server_that_keeps_sending_bytes(self):
        def slow_drip(handler):
            for _ in range(15):
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                time.sleep(0.05)

        with (
            _server(respond=slow_drip) as (url, _),
            self.assertRaisesRegex(Refuse, "timed out"),
        ):
            OpenAIChatModel(url, "test", timeout=0.2).infer("Act.", "Text.", "", 8)

    def test_misconfigured_urls_fail_before_loading_a_model_or_sending_text(self):
        for url, hosted in (
            ("https://example.invalid/v1", False),
            ("http://example.invalid/v1", True),
            ("http://127.0.0.1.example.invalid/v1", True),
            ("http://127.0.0.1@host.invalid/v1", True),
            ("http://127.0.0.1/v1?secret=x", False),
            ("http://127.0.0.1/v1/../hidden", False),
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                OpenAIChatModel(url, "test", allow_hosted=hosted)
        self.assertEqual(
            OpenAIChatModel(
                "https://example.invalid/v1", "test", allow_hosted=True
            ).endpoint[0],
            "https",
        )

    def test_redirect_is_refused_without_a_second_request(self):
        with _server(
            status=302, headers={"Location": "https://example.invalid/v1"}
        ) as (url, requests):
            result = decide("Archive Atlas.", OpenAIChatModel(url, "test"))
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["actions"], [])
        self.assertEqual(result["clarify"], "Model endpoint returned HTTP 302")


class RealModelProviderTests(unittest.TestCase):
    def exercise_model(self, model):
        result = decide("Archive Atlas.", model)
        self.assertEqual(
            result,
            {"actions": [{"verb": "archive", "target": "atlas"}], "clarify": None},
        )
        self.assertEqual(
            model.generate_json(
                'Return one JSON object with the key "step" and the value "archive".',
                "Observation: The enabled button says Archive. Choose that step.",
                grammar=_OBJECT_GRAMMAR,
                limit=64,
            ),
            {"step": "archive"},
        )

    @unittest.skipUnless(os.getenv("GLIDE_TEST_GGUF"), "provide GLIDE_TEST_GGUF")
    def test_real_local_model(self):
        self.exercise_model(LocalModel(os.environ["GLIDE_TEST_GGUF"]))

    @unittest.skipUnless(
        os.getenv("GLIDE_TEST_CHAT_URL"), "provide GLIDE_TEST_CHAT_URL"
    )
    def test_real_chat_model(self):
        model = OpenAIChatModel(
            os.environ["GLIDE_TEST_CHAT_URL"], os.environ["GLIDE_TEST_CHAT_MODEL"]
        )
        self.exercise_model(model)


if __name__ == "__main__":
    unittest.main()
