"""Exercise provider consent and revocation at the Python panel boundary."""

import asyncio
import base64
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .steer import Panel
from .steering import Steering
from .stream_types import Scene


def result(revision):
    return Scene(revision, b"fixture", ("Menu", "Toolbar")), {
        "Menu": (10, 10, 60, 30),
        "Toolbar": (75, 10, 150, 30),
    }


def start(provider, **values):
    return {"provider": provider, "consent": True, "pixels": "", **values}


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def panel(self, provider="openai", stream=None):
        return Panel(
            stream or Mock(), SimpleNamespace(provider=provider, tessdata=None)
        )

    async def test_no_factory_or_ocr_before_remote_consent(self):
        factory = Mock()
        stream = Steering(factory)
        self.addCleanup(stream.wait_closed)
        self.addCleanup(stream.close)
        panel = self.panel(stream=stream)
        audio = [0, base64.b64encode(bytes(2400)).decode("ascii")]
        with (
            patch("duplex.steer.read_scene") as ocr,
            patch("duplex.steer.snapshot") as snapshot,
        ):
            for rev, payload in enumerate(
                (
                    start("openai", consent=False),
                    start("openai", consent=1),
                    start("openai", consent="true"),
                    start("local"),
                    {},
                ),
                start=1,
            ):
                self.assertFalse(await panel.handle("start", rev, payload))
                self.assertFalse(await panel.handle("audio", rev, audio))
            factory.assert_not_called()
            snapshot.assert_not_called()
            ocr.assert_not_called()

    async def test_remote_modes_reject_screen_pixels_even_with_consent(self):
        with (
            patch("duplex.steer.read_scene") as ocr,
            patch("duplex.steer.snapshot") as snapshot,
        ):
            for provider in ("openai", "minicpm"):
                panel = self.panel(provider)
                self.assertFalse(
                    await panel.handle(
                        "start", 1, start(provider, pixels="private-fixture")
                    )
                )
                self.assertFalse(
                    await panel.handle(
                        "typed", 2, {"text": "show Menu", "pixels": "private-fixture"}
                    )
                )
                panel.stream.begin.assert_not_called()
            ocr.assert_not_called()
            snapshot.assert_not_called()

    async def test_only_authorized_scene_and_current_pcm_reach_provider(self):
        panel = self.panel()
        scene, boxes = result(1)
        with (
            patch("duplex.steer.read_scene", return_value=(scene, boxes)),
            patch("duplex.steer.snapshot"),
        ):
            self.assertTrue(await panel.handle("start", 1, start("openai")))
        panel.stream.begin.assert_called_once_with(scene, consent=True)
        pcm = bytes(2400)
        audio = [0, base64.b64encode(pcm).decode("ascii")]
        self.assertTrue(await panel.handle("audio", 1, audio))
        panel.stream.send.assert_called_once_with(1, 0, pcm)
        self.assertTrue(await panel.handle("stop", 2))
        self.assertFalse(await panel.handle("audio", 1, audio))
        self.assertFalse(await panel.handle("audio", 2, audio))
        panel.stream.send.assert_called_once()
        self.assertFalse(panel.active)
        self.assertEqual(panel.boxes, {})

    async def pending_ocr(self, panel, request, operation):
        started = threading.Event()
        release = threading.Event()

        def read(_image, _tessdata, revision):
            if revision == 1:
                started.set()
                if not release.wait(3):
                    raise TimeoutError
            return result(revision)

        with (
            patch("duplex.steer.read_scene", side_effect=read),
            patch("duplex.steer.snapshot"),
        ):
            pending = asyncio.create_task(panel.handle(*request))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                await operation()
            finally:
                release.set()
            return await pending

    async def test_stop_during_ocr_rejects_pending_start_for_every_provider(self):
        for kind in ("openai", "minicpm", "local"):
            panel = self.panel(kind)

            async def stop(panel=panel):
                self.assertTrue(await panel.handle("stop", 2))

            value = await self.pending_ocr(panel, ("start", 1, start(kind)), stop)
            self.assertFalse(value)
            panel.stream.begin.assert_not_called()
            self.assertFalse(panel.active)

    async def test_direct_lifecycle_stop_during_ocr_discards_late_work(self):
        for request in (
            ("start", 1, start("openai")),
            ("typed", 1, {"text": "show Menu", "pixels": ""}),
        ):
            panel = self.panel()

            async def stop(panel=panel):
                panel.stop()

            value = await self.pending_ocr(panel, request, stop)
            self.assertFalse(value)
            panel.stream.begin.assert_not_called()
            self.assertFalse(panel.active)

    async def test_newer_typed_command_wins_over_pending_ocr(self):
        panel = self.panel()
        newer = None

        async def supersede():
            nonlocal newer
            newer = await panel.handle(
                "typed", 2, {"text": "circle the Toolbar", "pixels": ""}
            )

        older = await self.pending_ocr(
            panel, ("typed", 1, {"text": "show Menu", "pixels": ""}), supersede
        )
        self.assertFalse(older)
        self.assertEqual(newer, ["circle", "Toolbar", (75, 10, 150, 30)])
        panel.stream.begin.assert_not_called()

    async def test_typed_alias_does_not_hide_duplicate_ocr_targets(self):
        panel = self.panel("local")
        scene = Scene(1, b"fixture", ("Menu",), ("The Menu",))
        with (
            patch("duplex.steer.snapshot"),
            patch(
                "duplex.steer.read_scene", return_value=(scene, {"Menu": (1, 1, 5, 5)})
            ),
        ):
            outcome = await panel.handle(
                "typed", 1, {"text": "show the menu", "pixels": ""}
            )
        self.assertEqual(outcome, ["abstain", "", None])

    async def test_hosted_panel_stopped_during_handshake_sends_no_user_content(self):
        from websockets.exceptions import ConnectionClosed

        from .check_openai_stream import emit, loopback, receive, synthetic_scene
        from .openai_stream import OpenAIStream

        with loopback() as (connector, peer):
            stream = Steering(lambda: OpenAIStream(connector, consent=True))
            try:
                panel = self.panel(stream=stream)
                with (
                    patch("duplex.steer.snapshot"),
                    patch(
                        "duplex.steer.read_scene",
                        return_value=(synthetic_scene(), {"ORCHID 73": (1, 1, 20, 30)}),
                    ),
                ):
                    self.assertTrue(await panel.handle("start", 1, start("openai")))
                ws = await asyncio.to_thread(peer.get, True, 2)
                emit(ws, "session.created", session={"type": "realtime"})
                receive(ws, "session.update")
                self.assertEqual(await panel.handle("poll", 1), [])
                self.assertFalse(
                    await panel.handle(
                        "audio", 1, [0, base64.b64encode(bytes(2400)).decode("ascii")]
                    )
                )
                self.assertTrue(await panel.handle("stop", 2))
                try:
                    emit(ws, "session.updated", session={"type": "realtime"})
                except ConnectionClosed:
                    pass
                with self.assertRaises(ConnectionClosed):
                    ws.recv(timeout=2)
            finally:
                stream.close()
                self.assertTrue(await asyncio.to_thread(stream.wait_closed))

    async def test_revoked_provider_factory_cannot_receive_a_scene_after_startup(self):
        entered, release, closed = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        provider = Mock()
        provider.close.side_effect = closed.set

        def factory():
            entered.set()
            if not release.wait(3):
                raise TimeoutError
            return provider

        stream = Steering(factory)
        self.addCleanup(stream.wait_closed)
        self.addCleanup(stream.close)
        panel = self.panel(stream=stream)
        with (
            patch("duplex.steer.snapshot"),
            patch("duplex.steer.read_scene", return_value=result(1)),
        ):
            self.assertTrue(await panel.handle("start", 1, start("openai")))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            self.assertTrue(await panel.handle("stop", 2))
        finally:
            release.set()
        self.assertTrue(await asyncio.to_thread(closed.wait, 2))
        provider.scene.assert_not_called()
        provider.audio.assert_not_called()


if __name__ == "__main__":
    unittest.main()
