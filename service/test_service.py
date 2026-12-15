import asyncio
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from language.planner import Refuse
from service.client import Client
from service.server import MAX_PENDING, MAX_SESSIONS, Clarify, Server
from service.worker import steps

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = {"verb": "archive", "target": "atlas"}
PIN = {"verb": "pin", "target": "fern"}


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.gate = asyncio.Event()
        self.released = []
        self.running = 0
        self.peak = 0

        async def produce(text):
            self.running += 1
            self.peak = max(self.peak, self.running)
            try:
                yield ARCHIVE
                if text == "slow":
                    await self.gate.wait()
                if text == "ambiguous":
                    raise Clarify("Ambiguous second operation")
                if text == "invalid":
                    yield {"verb": "shell"}
                elif text == "duplicate":
                    yield ARCHIVE
                else:
                    yield PIN
            finally:
                self.released.append(text)
                self.running -= 1

        self.server = Server(produce, self.events.append)
        self.token = self.open()

    async def asyncTearDown(self):
        await self.server.shutdown()

    def open(self):
        self.server.command({"op": "open"})
        return self.events[-1]["session"]

    def command(self, op, seq, token=None, **rest):
        self.server.command(
            {"session": token or self.token, "op": op, "seq": seq, **rest}
        )

    async def wait_for(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(0.001)

    def events_for(self, task, token=None):
        return [
            e["event"]
            for e in self.events
            if e.get("task") == task and e["session"] == (token or self.token)
        ]

    async def test_fifo_and_first_proposal_precedes_second_inference(self):
        self.command("plan", 1, text="slow")
        self.command("plan", 2, text="fast")
        await self.wait_for(lambda: "proposal" in self.events_for(1))
        self.assertEqual(self.events_for(2), ["queued"])
        self.gate.set()
        await self.server.sessions[self.token].runner
        for task in (1, 2):
            self.assertEqual(
                self.events_for(task),
                ["queued", "started", "proposal", "proposal", "complete"],
            )
            self.assertEqual(
                [
                    e["index"]
                    for e in self.events
                    if e.get("task") == task and "index" in e
                ],
                [1, 2],
            )

    async def test_cancel_active_and_queued_while_another_session_completes(self):
        other = self.open()
        self.command("plan", 1, text="slow")
        self.command("plan", 2, text="never started")
        self.command("plan", 1, token=other, text="fast")
        await self.wait_for(lambda: "proposal" in self.events_for(1))
        self.command("cancel", 3, task=2)
        self.command("cancel", 4, task=1)
        with self.assertRaises(ValueError):
            self.command("cancel", 5, task=1)
        await asyncio.gather(*(s.runner for s in self.server.sessions.values()))
        self.assertEqual(self.events_for(2), ["queued", "cancelled"])
        self.assertEqual(
            self.events_for(1), ["queued", "started", "proposal", "cancelled"]
        )
        self.assertEqual(self.events_for(1, other)[-1], "complete")
        self.assertEqual(sorted(self.released), ["fast", "slow"])

    async def test_preview_discarded_after_timeout_clarification_or_invalid_tail(self):
        self.server.timeout = 0.025
        for seq, text in enumerate(["slow", "ambiguous", "invalid", "duplicate"], 1):
            self.command("plan", seq, text=text)
        await self.server.sessions[self.token].runner
        for seq, terminal in enumerate(["failed", "clarify", "failed", "failed"], 1):
            self.assertEqual(
                self.events_for(seq), ["queued", "started", "proposal", terminal]
            )

    async def test_bounds_and_disconnect_cleanup(self):
        tokens = [self.token] + [self.open() for _ in range(MAX_SESSIONS - 1)]
        with self.assertRaises(ValueError):
            self.open()
        for token in tokens:
            for seq in range(1, MAX_PENDING + 1):
                self.command("plan", seq, token=token, text="slow")
            with self.assertRaises(ValueError):
                self.command("plan", MAX_PENDING + 1, token=token, text="slow")
        await self.wait_for(lambda: self.running == 2)
        await self.server.shutdown()
        self.assertEqual(self.peak, 2)
        self.assertEqual(self.running, 0)
        self.assertEqual(len(self.released), 2)

    async def test_sequence_and_session_replay_rejected(self):
        self.command("plan", 1, text="fast")
        for seq in (1, 3, True):
            with self.assertRaises(ValueError):
                self.command("plan", seq, text="fast")
        await self.server.sessions[self.token].runner
        with self.assertRaises(ValueError):
            self.command("cancel", 2, task=1)
        self.command("close", 3)
        with self.assertRaises(ValueError):
            self.command("plan", 4, text="fast")
        self.assertNotEqual(self.open(), self.token)


class WorkerTests(unittest.TestCase):
    def test_exact_literals_and_order(self):
        text = 'Create a PDF containing "A then B" then make a bar chart of Pens 7 and Ink 2'
        self.assertEqual(
            list(steps(text, None)),
            [
                {"verb": "pdf", "text": "A then B"},
                {"verb": "chart", "items": [["Pens", 7], ["Ink", 2]]},
            ],
        )

    def test_invalid_input_and_duplicate(self):
        for text in (
            "",
            "X" * 641,
            "A\nB",
            "<|bad",
            'Create a PDF containing "X" then create a PDF containing "X"',
        ):
            with self.subTest(text=text), self.assertRaises(Refuse):
                list(steps(text, None))


class WireTests(unittest.TestCase):
    def test_invalid_json_duplicate_fields_and_oversized_line(self):
        child = subprocess.run(
            [
                sys.executable,
                "-m",
                "service.server",
                "--planner-python",
                sys.executable,
                "--model",
                "absent",
            ],
            cwd=ROOT,
            input=b'not json\n{"op":"open","op":"open"}\n' + b"x" * 8193 + b"\n",
            capture_output=True,
            timeout=5,
            check=True,
        )
        self.assertEqual(child.stdout.count(b'"event": "error"'), 3)
        self.assertNotIn(b"opened", child.stdout)

    def test_missing_model_is_terminal(self):
        with Client(sys.executable, ROOT / "service" / "absent.gguf") as client:
            task = client.plan("Archive Atlas")
            self.assertEqual(
                [client.receive()["event"] for _ in range(3)],
                ["queued", "started", "failed"],
            )
            self.assertNotIn(task, client.pending)

    def test_client_rejects_wrong_session_index_terminal_count_and_replayed_proposal(
        self,
    ):
        base = {"session": "s", "task": 1}
        for packet in (
            {**base, "event": "proposal", "index": 1, "action": PIN},
            {**base, "event": "proposal", "index": 2, "action": ARCHIVE},
            {**base, "event": "proposal", "index": 2, "action": {"verb": "shell"}},
            {**base, "event": "complete", "count": 2},
            {**base, "event": "complete", "count": 1, "session": "other"},
        ):
            client = Client.__new__(Client)
            client.lock = threading.Lock()
            client.session = "s"
            client.pending = {1: {"state": "started", "actions": [ARCHIVE]}}
            client._read = lambda packet=packet: packet
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                client.receive()


if __name__ == "__main__":
    unittest.main()
