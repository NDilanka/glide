"""Synthetic wire tests. No credentials, devices or hosted connections."""

import threading
import time
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from unittest.mock import Mock, patch

from .check_openai_stream import (
    configure,
    emit,
    finish,
    loopback,
    receive,
    scripted,
    stop_turn,
    synthetic_scene,
    wait_update,
)
from .openai_stream import MAX_PACKET, OpenAIStream, openai_stream
from .realtime import openai_socket


class OpenAIStreamTests(unittest.TestCase):
    @contextmanager
    def session(self, labels=("Menu",)):
        scene = synthetic_scene(labels)
        with (
            loopback() as (connector, peer),
            closing(OpenAIStream(connector, consent=True)) as stream,
        ):
            ws = peer.get(timeout=3)
            stream.scene(scene)
            configure(ws)
            receive(ws, "conversation.item.create")
            yield stream, ws, scene

    def test_no_connection_without_explicit_consent(self):
        connector = Mock()
        for consent in [False, None, 1, "yes"]:
            with self.assertRaises(PermissionError):
                OpenAIStream(connector, consent=consent)
        connector.assert_not_called()

    def test_wire_exchange(self):
        self.assertTrue(scripted()["passed"])

    def test_negotiation_precedes_data_and_factory_uses_bounded_message_limit(self):
        # Patch the connector before constructing the provider. No key leaves the process.
        with (
            loopback() as (connector, peer),
            patch(
                "duplex.openai_stream.openai_socket",
                side_effect=lambda key, max_size: connector(),
            ) as dial,
            closing(openai_stream("test-placeholder", consent=True)) as stream,
        ):
            ws = peer.get(timeout=3)
            dial.assert_called_once_with("test-placeholder", max_size=MAX_PACKET)
            stream.scene(synthetic_scene())
            stream.audio(bytes(2400))
            with self.assertRaises(TimeoutError):
                ws.recv(timeout=0.03)
            emit(ws, "session.created", session={"type": "realtime"})
            receive(ws, "session.update")
            with self.assertRaises(TimeoutError):
                ws.recv(timeout=0.03)
            emit(ws, "session.updated", session={"type": "realtime"})
            receive(ws, "conversation.item.create")
            receive(ws, "input_audio_buffer.append")

    def test_ready_follows_session_update_and_revocation_blocks_later_input(self):
        with (
            loopback() as (connector, peer),
            closing(OpenAIStream(connector, consent=True)) as stream,
        ):
            cancelled = threading.Event()
            outcome = []
            waiter = threading.Thread(
                target=lambda: outcome.append(stream.wait_ready(cancelled))
            )
            waiter.start()
            ws = peer.get(timeout=2)
            emit(ws, "session.created", session={"type": "realtime"})
            receive(ws, "session.update")
            waiter.join(0.04)
            self.assertTrue(waiter.is_alive())
            emit(ws, "session.updated", session={"type": "realtime"})
            waiter.join(1)
            self.assertEqual(outcome, [True])
            stream.scene(synthetic_scene())
            receive(ws, "conversation.item.create")
            cancelled.set()
            with self.assertRaises(RuntimeError):
                stream.audio(bytes(2400))

    def test_stop_while_waiting_for_session_ack_is_prompt(self):
        with (
            loopback() as (connector, peer),
            closing(OpenAIStream(connector, consent=True)) as stream,
        ):
            ws = peer.get(timeout=2)
            cancelled = threading.Event()
            outcome = []
            waiter = threading.Thread(
                target=lambda: outcome.append(stream.wait_ready(cancelled))
            )
            waiter.start()
            emit(ws, "session.created", session={"type": "realtime"})
            receive(ws, "session.update")
            cancelled.set()
            waiter.join(0.3)
            self.assertEqual(outcome, [False])
            with self.assertRaises(RuntimeError):
                stream.scene(synthetic_scene())

    def test_invalid_socket_bound_never_dials(self):
        with patch("socket.create_connection") as dial:
            for size in (None, True, 0, -1, 12 * 1024 * 1024 + 1):
                with (
                    self.assertRaises(ValueError),
                    openai_socket("test-placeholder", max_size=size),
                ):
                    self.fail("Unbounded message size")
            dial.assert_not_called()

    def test_late_response_creation_and_old_transcripts_after_interrupt(self):
        with self.session() as (stream, ws, _):
            emit(ws, "input_audio_buffer.speech_started", item_id="a")
            wait_update(stream, "speech")
            meta = stop_turn(ws, "a")
            stream.interrupt()
            receive(ws, "input_audio_buffer.clear")
            emit(ws, "response.created", response={"id": "old", "metadata": meta})
            self.assertEqual("old", receive(ws, "response.cancel")["response_id"])
            emit(ws, "input_audio_buffer.cleared")
            emit(ws, "input_audio_buffer.speech_started", item_id="b")
            wait_update(stream, "speech")
            emit(
                ws,
                "conversation.item.input_audio_transcription.delta",
                item_id="a",
                delta="stale",
            )
            finish(ws, "old", "HIGHLIGHT Menu")
            emit(
                ws,
                "conversation.item.input_audio_transcription.delta",
                item_id="b",
                delta="which",
            )
            emit(
                ws,
                "conversation.item.input_audio_transcription.completed",
                item_id="b",
                transcript="which one",
            )
            # The subsequent response.create acts as a read barrier.
            stop_turn(ws, "b")
            events = stream.poll()
            self.assertEqual(
                ["which", "which one"], [e.text for e in events if e.kind == "partial"]
            )
            self.assertFalse(
                any(e.kind in ("answer", "preview", "final") for e in events)
            )

    def test_second_turn_waits_for_cancelled_response_to_leave_default_conversation(
        self,
    ):
        with self.session() as (stream, ws, _):
            emit(ws, "input_audio_buffer.speech_started", item_id="a")
            first = stop_turn(ws, "a")
            emit(ws, "input_audio_buffer.speech_started", item_id="b")
            emit(ws, "input_audio_buffer.speech_stopped", item_id="b")
            emit(ws, "input_audio_buffer.committed", item_id="b")
            # The first inference exists but its response.created arrived late.
            emit(ws, "response.created", response={"id": "r1", "metadata": first})
            self.assertEqual(receive(ws, "response.cancel")["response_id"], "r1")
            with self.assertRaises(TimeoutError):
                ws.recv(timeout=0.05)
            emit(ws, "response.done", response={"id": "r1", "status": "cancelled"})
            second = receive(ws, "response.create")["response"]["metadata"]
            emit(ws, "response.created", response={"id": "r2", "metadata": second})
            finish(ws, "r2", "HIGHLIGHT Menu")
            self.assertEqual(wait_update(stream, "final").text, "Menu")

    def test_scene_change_rejects_delayed_answers_and_binds_new_revision(self):
        with self.session() as (stream, ws, scene):
            emit(ws, "input_audio_buffer.speech_started", item_id="a")
            meta = stop_turn(ws, "a")
            emit(ws, "response.created", response={"id": "first", "metadata": meta})
            emit(
                ws,
                "response.output_text.delta",
                response_id="first",
                delta="HIGHLIGHT Menu",
            )
            self.assertEqual(wait_update(stream, "preview").revision, 1)
            stream.scene(replace(scene, revision=2, labels=("Settings",)))
            receive(ws, "response.cancel")
            receive(ws, "input_audio_buffer.clear")
            self.assertEqual(
                receive(ws, "conversation.item.delete")["item_id"], "scene-1"
            )
            receive(ws, "conversation.item.create")
            emit(ws, "input_audio_buffer.cleared")
            emit(ws, "response.done", response={"id": "first", "status": "completed"})
            emit(ws, "input_audio_buffer.speech_started", item_id="b")
            fresh = stop_turn(ws, "b")
            events = stream.poll()
            self.assertFalse(
                any(e.kind in ("preview", "final", "answer") for e in events)
            )
            emit(ws, "response.created", response={"id": "second", "metadata": fresh})
            finish(ws, "second", "HIGHLIGHT Settings")
            updated = wait_update(stream, "final")
            self.assertEqual((updated.text, updated.revision), ("Settings", 2))

    def test_unmatched_label_duplicate_and_general_answer(self):
        for text in (
            "HIGHLIGHT Menu",
            "HIGHLIGHT File",
            "ANSWER Two buttons are visible.",
        ):
            with (
                self.subTest(kind=text.split()[0]),
                self.session(("Menu", "Menu")) as (stream, ws, _),
            ):
                emit(ws, "input_audio_buffer.speech_started", item_id="a")
                meta = stop_turn(ws, "a")
                emit(ws, "response.created", response={"id": "r", "metadata": meta})
                finish(ws, "r", text)
                answer = wait_update(stream, "answer")
                self.assertEqual(
                    answer.text,
                    "Two buttons are visible."
                    if text.startswith("ANSWER")
                    else "I couldn't match a unique visible label.",
                )

    def test_preview_retracted_when_a_later_delta_changes_label(self):
        with self.session() as (stream, ws, _):
            emit(ws, "input_audio_buffer.speech_started", item_id="a")
            meta = stop_turn(ws, "a")
            emit(ws, "response.created", response={"id": "r", "metadata": meta})
            emit(
                ws,
                "response.output_text.delta",
                response_id="r",
                delta="HIGHLIGHT Menu",
            )
            self.assertEqual(wait_update(stream, "preview").text, "Menu")
            emit(ws, "response.output_text.delta", response_id="r", delta=" bar")
            wait_update(stream, "clear")
            emit(
                ws,
                "response.output_text.done",
                response_id="r",
                text="HIGHLIGHT Menu bar",
            )
            emit(ws, "response.done", response={"id": "r", "status": "completed"})
            wait_update(stream, "answer")

    def test_stop_during_blocked_handshake_is_bounded_and_discards_input(self):
        entered = threading.Event()
        release = threading.Event()
        ws = Mock()

        @contextmanager
        def connect():
            entered.set()
            release.wait(3)
            yield ws

        stream = OpenAIStream(connect, consent=True)
        try:
            self.assertTrue(entered.wait(1))
            stream.scene(synthetic_scene())
            stream.audio(bytes(2400))
            start = time.monotonic()
            stream.close()
            self.assertLess(time.monotonic() - start, 1)
            with self.assertRaises(RuntimeError):
                stream.audio(bytes(2400))
        finally:
            release.set()
            stream.close()
        ws.send.assert_not_called()
        self.assertEqual(stream.poll(), [])

    def test_tool_and_provider_error_are_redacted(self):
        for kind in ("tool", "error"):
            with self.subTest(kind=kind), self.session() as (stream, ws, scene):
                if kind == "tool":
                    emit(ws, "input_audio_buffer.speech_started", item_id="a")
                    meta = stop_turn(ws, "a")
                    emit(ws, "response.created", response={"id": "r", "metadata": meta})
                    emit(
                        ws,
                        "response.output_item.added",
                        response_id="r",
                        item={"type": "function_call"},
                    )
                else:
                    emit(
                        ws,
                        "error",
                        error={
                            "code": "invalid_request",
                            "message": "sensitive fixture text",
                        },
                    )
                update = wait_update(stream, "error")
                self.assertEqual(update.revision, scene.revision)
                self.assertEqual(update.text, "The Realtime connection stopped.")
                self.assertEqual(stream.poll(), [])


if __name__ == "__main__":
    unittest.main()
