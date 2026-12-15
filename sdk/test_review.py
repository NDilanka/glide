import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from language.provider import Refuse
from sdk import ReviewPlanner
from sdk.mcp import TOOL, VERSION, Server


def rpc(method, params, rid=None):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if rid is not None:
        message["id"] = rid
    return json.dumps(message)


INIT = {
    "protocolVersion": VERSION,
    "clientInfo": {"name": "fixture", "version": "1"},
    "capabilities": {},
}
CALL = {"name": TOOL["name"], "arguments": {"instruction": "Pin Fern."}}
PIN = {"verb": "pin", "target": "fern"}


class ReviewTests(unittest.TestCase):
    def test_offline_example_and_literal_pdf(self):
        planner = ReviewPlanner()
        with patch("socket.socket", side_effect=AssertionError("unexpected socket")):
            proposed = planner.propose(
                "Archive Atlas, then pin Fern, then download Basil."
            )
            self.assertEqual(
                proposed,
                {
                    "status": "review_required",
                    "actions": [
                        {"verb": "archive", "target": "atlas"},
                        PIN,
                        {"verb": "download", "target": "basil"},
                    ],
                },
            )
            literal = planner.propose('Create a PDF containing "Pin Fern."')
            self.assertEqual(literal["actions"], [{"verb": "pdf", "text": "Pin Fern."}])
            with self.assertRaises(Refuse):
                planner.propose("Pin Fern, then delete everything.")

    def test_malformed_plans_rejected_in_full(self):
        for actions in (
            None,
            [],
            {},
            [PIN] * 5,
            [PIN, PIN],
            [PIN, {"verb": "shell"}],
            [{"verb": "pin", "target": "fern", "approved": True}],
            [{"verb": "sheet", "items": [["a", True]]}],
        ):
            with (
                self.subTest(actions=actions),
                patch("sdk.review.planner.plan", return_value=actions),
                self.assertRaises(Refuse),
            ):
                ReviewPlanner().propose("Pin Fern.")

    def test_stop_before_and_during_planning(self):
        stopped = threading.Event()
        stopped.set()
        with self.assertRaises(InterruptedError):
            ReviewPlanner().propose("Pin Fern.", stop=stopped)
        stopped.clear()

        def late(*args, **kwargs):
            stopped.set()
            return [PIN]

        with (
            patch("sdk.review.planner.plan", side_effect=late),
            self.assertRaises(InterruptedError),
        ):
            ReviewPlanner().propose("Pin Fern.", stop=stopped)


class McpTests(unittest.TestCase):
    def setUp(self):
        self.output = []
        self.server = Server(ReviewPlanner(), self.output.append)
        self.addCleanup(self.server.close)

    def init(self):
        self.server.receive(rpc("initialize", INIT, 1))
        self.server.receive(rpc("notifications/initialized", {}))

    def test_invalid_tools_arguments_and_wire(self):
        self.server.receive(rpc("tools/call", CALL, 1))
        self.assertEqual(self.output[-1]["error"]["code"], -32002)
        self.init()
        self.server.receive("broken json")
        self.assertEqual(self.output[-1]["error"]["code"], -32700)
        for params in (
            {"name": "run", "arguments": CALL["arguments"]},
            {**CALL, "approved": True},
            {"name": TOOL["name"], "arguments": []},
            {
                "name": TOOL["name"],
                "arguments": {"instruction": "Pin Fern.", "path": "/"},
            },
            {"name": TOOL["name"], "arguments": {"instruction": "\n"}},
            {"name": TOOL["name"], "arguments": {"instruction": "x" * 641}},
        ):
            with self.subTest(params=params):
                self.server.receive(rpc("tools/call", params, 2))
                self.assertEqual(self.output[-1]["error"]["code"], -32602)
                self.assertIsNone(self.server.worker)
        self.server.receive(rpc("resources/read", {"uri": "file:///fixture"}, 3))
        self.assertEqual(self.output[-1]["error"]["code"], -32601)

    def test_cancel_discards_late_result_and_allows_fresh_call(self):
        self.init()
        started, release = threading.Event(), threading.Event()

        def delayed(*args, **kwargs):
            started.set()
            release.wait(3)
            return {"status": "review_required", "actions": [PIN]}

        with patch.object(self.server.planner, "propose", side_effect=delayed):
            self.server.receive(rpc("tools/call", CALL, "a"))
            self.assertTrue(started.wait(2))
            self.server.receive(rpc("notifications/cancelled", {"requestId": "wrong"}))
            self.assertFalse(self.server.stop.is_set())
            self.server.receive(rpc("notifications/cancelled", {"requestId": "a"}))
            self.assertTrue(self.server.stop.is_set())
            self.server.receive(rpc("tools/call", CALL, "b"))
            self.assertIn("error", self.output[-1])
            self.server.receive(rpc("ping", {}, "c"))
            self.assertEqual(self.output[-1]["result"], {})
            release.set()
            self.server.worker.join(2)
            self.assertFalse(self.server.worker.is_alive())
            self.assertNotIn("a", [response["id"] for response in self.output])

        self.server.receive(rpc("tools/call", CALL, "d"))
        self.server.worker.join(2)
        proposal = json.loads(self.output[-1]["result"]["content"][0]["text"])
        self.assertEqual(proposal["actions"], [PIN])

    def test_wire_stdio_handshake_list_call_and_eof(self):
        root = Path(__file__).resolve().parents[1]
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(root / "sdk/mcp.py")],
            cwd=root / "sdk",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as child:

            def send(method, params, rid=None):
                child.stdin.write(rpc(method, params, rid) + "\n")
                child.stdin.flush()
                if rid is not None:
                    return json.loads(child.stdout.readline())

            try:
                self.assertEqual(
                    send("initialize", INIT, 1)["result"]["protocolVersion"], VERSION
                )
                send("notifications/initialized", {})
                tools = send("tools/list", {}, 2)["result"]["tools"]
                self.assertEqual([t["name"] for t in tools], ["glide_propose_plan"])
                result = send("tools/call", CALL, 3)["result"]["content"][0]
                self.assertEqual(
                    json.loads(result["text"]),
                    {"status": "review_required", "actions": [PIN]},
                )
                self.assertEqual(
                    send("tools/call", {"name": "approve", "arguments": {}}, 4)[
                        "error"
                    ]["code"],
                    -32602,
                )
                child.stdin.close()
                self.assertEqual(child.wait(timeout=3), 0)
            finally:
                if child.poll() is None:
                    child.kill()


if __name__ == "__main__":
    unittest.main()
