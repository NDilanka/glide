"""Exercise the real Rust qualification CLI with an in-memory UIA stand-in."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "target/debug/examples/windows_workflow"


class WorkflowTests(unittest.TestCase):
    def exercise(self, item="Quartz", fault=None):
        scope = [117, 645101112130000000, 75943]
        pointer = [92, 41]
        buttons = {1: "Choose Quartz", 2: "Choose Cobalt"}
        confirmed = []
        report = None
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory, "workflow.state")
            state.write_text("None\nNone\n")
            with subprocess.Popen(
                [BINARY, state, item], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            ) as proc:
                for command in proc.stdout:
                    command = command.rstrip("\n")
                    if command == "identity":
                        reply = scope
                    elif command == "snapshot":
                        reply = {"identity": scope, "rows": [
                            {"id": key, "name": name, "enabled": True, "x": 12, "y": key * 32,
                             "width": 120, "height": 32}
                            for key, name in buttons.items()
                        ]}
                    elif command == "desktop":
                        reply = {"identity": scope, "pointer": pointer, "foreground": 67}
                    elif command.startswith("invoke "):
                        target = buttons[int(command.removeprefix("invoke "))]
                        confirmed.append(target)
                        if target.startswith("Choose "):
                            selected = target.removeprefix("Choose ")
                            buttons = {1: "Choose Quartz", 2: "Choose Cobalt",
                                       len(confirmed) + 10: "Confirm item"}
                            if fault != "lost effect":
                                state.write_text(f"{selected}\nNone\n")
                        else:
                            state.write_text(f"{item}\n{item}:1\n")
                        if fault == "moved pointer":
                            pointer[0] += 1
                        reply = True
                    elif command.startswith("result "):
                        report = json.loads(command.removeprefix("result "))
                        break
                    else:
                        self.fail(f"unexpected command {command!r}")
                    proc.stdin.write(json.dumps(reply) + "\n")
                    proc.stdin.flush()
                _, error = proc.communicate(timeout=5)
        return proc.returncode, error, confirmed, report

    def test_both_items(self):
        for item, alternate in [("Quartz", "Cobalt"), ("Cobalt", "Quartz")]:
            with self.subTest(item=item):
                code, error, actions, result = self.exercise(item)
                self.assertEqual(code, 0, error)
                self.assertEqual(actions, [f"Choose {alternate}", f"Choose {item}", "Confirm item"])
                self.assertEqual(result, {
                    "receipt": f"{item}:1", "submitted": 3,
                    "rejections": ["WrongWindow", "StaleControl", "Revoked", "StaleObservation"],
                })

    def test_fail_closed_after_dispatch(self):
        for fault, reason in [("lost effect", "EffectUnverified"), ("moved pointer", "DesktopChanged")]:
            with self.subTest(fault=fault):
                code, error, actions, result = self.exercise(fault=fault)
                self.assertNotEqual(code, 0)
                self.assertIn(reason, error)
                self.assertEqual(actions, ["Choose Cobalt"])
                self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
