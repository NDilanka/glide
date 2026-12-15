import json
import os
import select
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

BRIDGE = Path(__file__).with_name("plan.py")


class BridgeTests(unittest.TestCase):
    def events(self, cancel=False):
        with tempfile.TemporaryDirectory() as directory:
            worker = Path(directory) / "worker"
            terminal = "import time\ntime.sleep(30)" if cancel else 'print(\'{"done": true}\', flush=True)'
            worker.write_text(
                f"#!{sys.executable}\n"
                "import sys\nsys.stdin.readline()\n"
                "print('{\"action\": {\"verb\": \"archive\", \"target\": \"atlas\"}}', flush=True)\n"
                f"{terminal}\n",
                encoding="utf-8",
            )
            worker.chmod(0o700)
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(BRIDGE), str(worker), "unused.gguf"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            ) as child:
                events = []
                pending = b""
                try:
                    child.stdin.write(b'"Archive Atlas"\n')
                    child.stdin.flush()
                    deadline = time.monotonic() + 5
                    while len(events) < 4:
                        ready, _, _ = select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))
                        self.assertTrue(ready, "Timed out waiting for an event")
                        chunk = os.read(child.stdout.fileno(), 4096)
                        self.assertTrue(chunk, "Bridge exited early")
                        pending += chunk
                        while b"\n" in pending:
                            raw, pending = pending.split(b"\n", 1)
                            packet = json.loads(raw)
                            events.append(packet)
                            if cancel and packet["event"] == "proposal":
                                child.stdin.close()
                    self.assertEqual(child.wait(timeout=5), 0)
                    return events
                finally:
                    child.stdin.close()
                    if child.poll() is None:
                        child.wait(timeout=12)

    def test_stream_validated_proposal_to_completion(self):
        events = self.events()
        self.assertEqual([packet["event"] for packet in events], ["queued", "started", "proposal", "complete"])
        self.assertEqual(events[2]["action"], {"verb": "archive", "target": "atlas"})
        self.assertEqual(events[-1]["count"], 1)

    def test_closing_stdin_cancels_after_streamed_proposal(self):
        events = self.events(cancel=True)
        self.assertEqual([packet["event"] for packet in events], ["queued", "started", "proposal", "cancelled"])
