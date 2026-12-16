"""MiniCPM-o 4.5 Gateway protocol tests using real loopback sockets, synthetic data and no weights."""

import base64
import io
import json
import queue
import struct
import threading
import time
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch

from PIL import Image
from websockets.sync.server import serve

from .minicpm_stream import DEFAULT_ENDPOINT, minicpm_stream
from .stream_types import Scene


def scene(revision=1, labels=("Menu", "File")):
    buf = io.BytesIO()
    Image.new("RGB", (128, 64), "#0066ff").save(buf, "PNG")
    return Scene(revision, buf.getvalue(), labels)


@contextmanager
def gateway(allow_created=None):
    peers = queue.Queue()
    done = threading.Event()

    def handle(ws):
        ws.send(json.dumps({"type": "session.queued", "position": 1}))
        ws.send(json.dumps({"type": "session.queue_done"}))
        init = json.loads(ws.recv(timeout=2))
        if allow_created is not None:
            allow_created[0].set()
            if not allow_created[1].wait(2):
                return
        ws.send(
            json.dumps(
                {
                    "type": "session.created",
                    "mode": "full_duplex",
                    "session_id": "fixture",
                }
            )
        )
        peers.put((ws, init))
        done.wait(6)

    with serve(handle, "127.0.0.1", 0, close_timeout=0.4) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        port = server.socket.getsockname()[1]
        try:
            yield f"ws://127.0.0.1:{port}/v1/realtime?mode=video", peers
        finally:
            done.set()
            server.shutdown()
            worker.join(1)


def delta(ws, kind, **fields):
    ws.send(
        json.dumps(
            {
                "type": "response.output.delta",
                "kind": kind,
                "session_id": "fixture",
                **fields,
            }
        )
    )


def wait(provider, kind):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        for update in provider.poll():
            if update.kind == kind:
                return update
            if update.kind == "error":
                raise AssertionError("Unexpected provider error.")
        time.sleep(0.005)
    raise AssertionError(f"No {kind} update")


class MiniCPMStreamTests(unittest.TestCase):
    def test_consent_and_literal_loopback_before_connect(self):
        path = "/v1/realtime?mode=video"
        with patch("socket.create_connection") as socket:
            for consent in (1, "true", False, None):
                with self.assertRaises(PermissionError):
                    minicpm_stream(consent=consent)
            for endpoint in (
                "ws://localhost:8006" + path,
                "wss://203.0.113.5:8006" + path,
                "ws://127.0.0.1@host.example:8006" + path,
                "ws://user@127.0.0.1" + path,
                "ws://127.0.0.1:8006/v1/realtime?mode=chat",
                "wss://[::1%25zone]:8006" + path,
                "ws://127.0.0.1:8006" + path + "#fragment",
                "ws://127.0.0.1:0" + path,
            ):
                with self.assertRaises(ValueError):
                    minicpm_stream(consent=True, endpoint=endpoint)
            with (
                closing(minicpm_stream(consent=True)),
                closing(
                    minicpm_stream(consent=True, endpoint="ws://[::1]:8006" + path)
                ),
            ):
                socket.assert_not_called()
        self.assertEqual(DEFAULT_ENDPOINT, "wss://127.0.0.1:8006" + path)

    def test_prepared_socket_reused_only_after_acknowledged_session(self):
        initialized, allow_created = threading.Event(), threading.Event()
        with (
            gateway((initialized, allow_created)) as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            cancelled = threading.Event()
            outcome = []
            waiter = threading.Thread(
                target=lambda: outcome.append(stream.wait_ready(cancelled))
            )
            waiter.start()
            self.assertTrue(initialized.wait(1))
            waiter.join(0.04)
            self.assertTrue(waiter.is_alive())
            allow_created.set()
            waiter.join(1)
            self.assertEqual(outcome, [True])
            ws, _ = peers.get(timeout=1)
            stream.scene(scene())
            self.assertTrue(peers.empty())
            for _ in range(20):
                stream.audio(bytes(2400))
            self.assertEqual(json.loads(ws.recv(timeout=2))["type"], "input.append")
            cancelled.set()
            with self.assertRaises(RuntimeError):
                stream.audio(bytes(2400))

    def test_revoked_preparation_never_releases_media(self):
        initialized, allow_created = threading.Event(), threading.Event()
        with (
            gateway((initialized, allow_created)) as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            cancelled = threading.Event()
            outcome = []
            waiter = threading.Thread(
                target=lambda: outcome.append(stream.wait_ready(cancelled))
            )
            waiter.start()
            self.assertTrue(initialized.wait(1))
            cancelled.set()
            waiter.join(0.3)
            self.assertEqual(outcome, [False])
            with self.assertRaises(RuntimeError):
                stream.scene(scene())
            # Server exits the deliberately stalled session without accepting any input.
            self.assertTrue(peers.empty())

    def test_synthetic_multimodal_wire_continues_input_while_model_speaks(self):
        with (
            gateway() as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            stream.scene(scene())
            ws, init = peers.get(timeout=2)
            self.assertEqual(ws.request.path, "/v1/realtime?mode=video")
            self.assertEqual(init["type"], "session.init")
            self.assertEqual(init["payload"]["config"], {"generate_audio": False})
            # 3 source samples map to 2 fractional-area samples, with known exact values.
            block = struct.pack("<hhh", 0, 12288, -12288) * 400
            for _ in range(19):
                stream.audio(block)
            with self.assertRaises(TimeoutError):
                ws.recv(timeout=0.03)
            stream.audio(block)
            packet = json.loads(ws.recv(timeout=2))
            self.assertEqual(packet["type"], "input.append")
            unit = packet["input"]
            self.assertFalse(unit["force_listen"])
            self.assertEqual(unit["max_slice_nums"], 1)
            decoded = base64.b64decode(unit["audio"])
            self.assertEqual(decoded, struct.pack("<ff", 0.125, -0.125) * 8000)
            with Image.open(
                io.BytesIO(base64.b64decode(unit["video_frames"][0]))
            ) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertEqual(im.size, (128, 64))
                self.assertLess(abs(im.getpixel((4, 4))[2] - 255), 3)

            delta(ws, "listen")
            delta(ws, "text", text="HIGH")
            delta(ws, "text", text="LIGHT Menu")
            preview = wait(stream, "preview")
            self.assertEqual((preview.text, preview.revision), ("Menu", 1))
            for _ in range(20):
                stream.audio(bytes(2400))
            self.assertEqual(json.loads(ws.recv(timeout=2))["type"], "input.append")
            delta(ws, "audio", audio="synthetic-discarded")
            delta(ws, "listen")
            self.assertEqual(wait(stream, "final").text, "Menu")
            delta(ws, "text", text="ANSWER I see a blue background.")
            delta(ws, "listen")
            self.assertEqual(wait(stream, "answer").text, "I see a blue background.")
            stream.close()
            self.assertEqual(
                json.loads(ws.recv(timeout=2)),
                {"type": "session.close", "reason": "user_stop"},
            )

    def test_interrupt_rotates_session_drops_partial_audio_and_stale_deltas(self):
        with (
            gateway() as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            stream.scene(scene())
            ws, _ = peers.get(timeout=2)
            stream.audio(bytes(2400))
            delta(ws, "text", text="HIGHLIGHT Menu")
            wait(stream, "preview")
            delta(ws, "listen")
            # Both queued results and any in-flight old socket events are revoked.
            stream.interrupt()
            self.assertEqual([e.kind for e in stream.poll()], ["clear"])
            self.assertEqual(json.loads(ws.recv(timeout=2))["type"], "session.close")
            for _ in range(19):
                stream.audio(bytes(2400))
            fresh, _ = peers.get(timeout=2)
            with self.assertRaises(TimeoutError):
                fresh.recv(timeout=0.03)
            stream.audio(bytes(2400))
            self.assertEqual(json.loads(fresh.recv(timeout=2))["type"], "input.append")
            delta(fresh, "text", text="HIGHLIGHT File")
            delta(fresh, "listen")
            self.assertEqual(wait(stream, "final").text, "File")
            self.assertEqual(stream.poll(), [])

    def test_fresh_view_and_ambiguous_labels(self):
        with (
            gateway() as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            stream.scene(scene())
            old, _ = peers.get(timeout=2)
            delta(old, "text", text="HIGHLIGHT Menu")
            wait(stream, "preview")
            stream.scene(scene(2, ("File", "FILE")))
            self.assertEqual(json.loads(old.recv(timeout=2))["type"], "session.close")
            ws, _ = peers.get(timeout=2)
            delta(ws, "text", text="HIGHLIGHT File")
            delta(ws, "listen")
            ans = wait(stream, "answer")
            self.assertEqual(
                (ans.revision, ans.text),
                (2, "I couldn't match a unique visible label."),
            )

    def test_server_errors_redacted_no_provider_fallback(self):
        with (
            gateway() as (url, peers),
            closing(minicpm_stream(consent=True, endpoint=url)) as stream,
        ):
            stream.scene(scene())
            ws, _ = peers.get(timeout=2)
            ws.send(
                json.dumps({"type": "error", "error": {"message": "synthetic-private"}})
            )
            event = wait(stream, "error")
            self.assertEqual(
                (event.revision, event.text), (1, "Local MiniCPM session stopped.")
            )
            with self.assertRaises(RuntimeError):
                stream.audio(bytes(2400))
            self.assertTrue(peers.empty())


if __name__ == "__main__":
    unittest.main()
