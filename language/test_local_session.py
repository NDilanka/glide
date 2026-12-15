"""Exercise planner process boundaries without model weights."""

import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from local_session import LocalSession
from planner import Refuse

STUB = """
import json, os, sys, time
assert "GLIDE_OPENAI_API_KEY" not in os.environ
for line in sys.stdin:
    token, text = json.loads(line)
    if text == "hang":
        time.sleep(60)
    if text == "missing":
        break
    if text == "garbage":
        print("!", flush=True)
        continue
    if text == "huge":
        print("x"*80001, flush=True)
        continue
    if text == "old":
        token = "stale"
    target = "coral" if text != "invalid" else "atlas"
    packet = [token, {"actions": [{"verb": "pin", "target": target}], "clarify": None}]
    print(json.dumps(packet), flush=True)
    if text == "duplicate":
        print(json.dumps(packet), flush=True)
"""


class TestSession(unittest.TestCase):
    def setUp(self):
        self.session = LocalSession(sys.executable, ".", timeout=3)
        self.session.command = [sys.executable, "-I", "-u", "-c", STUB]
        self.stop = threading.Event()
        self.addCleanup(self.session.close)

    def ask(self, text):
        return self.session.request(text, self.stop)

    def test_refuse_invalid_and_restart(self):
        for text in ["missing", "old", "garbage", "huge", "invalid"]:
            with self.subTest(text=text):
                with self.assertRaises((Refuse, RuntimeError)):
                    self.ask(text)
                self.assertIsNone(self.session._child)
                self.assertEqual(self.ask("new")["actions"][0]["target"], "coral")

    def test_duplicate_never_authorizes_next_request(self):
        self.ask("duplicate")
        with self.assertRaises(RuntimeError):
            self.ask("new")
        self.assertIsNone(self.session._child)

    def test_no_worker_when_stopped_or_too_long(self):
        with self.assertRaises(ValueError):
            self.ask("x" * 641)
        self.stop.set()
        with self.assertRaises(InterruptedError):
            self.ask("x")
        self.assertIsNone(self.session._child)

    def test_busy_and_close(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.ask, "hang")
            deadline = time.monotonic() + 2
            while not self.session._busy and time.monotonic() < deadline:
                time.sleep(0.002)
            self.assertTrue(self.session._busy)
            child = self.session._child
            with self.assertRaises(RuntimeError):
                self.ask("overlap")
            self.session.close()
            with self.assertRaises(InterruptedError):
                pending.result(timeout=2)
            self.assertIsNotNone(child.poll())
            with self.assertRaises(InterruptedError):
                self.ask("after close")

    def test_timeout_retires_worker(self):
        self.ask("new")
        child = self.session._child
        self.session.timeout = 0.15
        with self.assertRaises(TimeoutError):
            self.ask("hang")
        self.assertIsNotNone(child.poll())
        self.assertIsNone(self.session._child)

    def test_prepare_starts_empty_and_expires(self):
        self.session.idle_seconds = 0.3
        self.assertTrue(self.session.prepare())
        child = self.session._child
        self.assertFalse(self.session.prepare())
        self.assertFalse(self.session._busy)
        self.ask("new")
        self.assertIs(child, self.session._child)
        child.wait(timeout=3)
        self.assertIsNone(self.session._child)
        self.session.close()
        self.assertFalse(self.session.prepare())
