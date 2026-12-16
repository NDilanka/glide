"""Verify fixed orchestration and receipt bounds without opening a browser."""

import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from eval import check_review_host as host


def _browser_receipt(name):
    flags, counts = host._BROWSER_RECEIPTS[name]
    return json.dumps(
        {
            "synthetic": True,
            "browser_version": "1.2.3.4",
            **dict.fromkeys(flags, True),
            **counts,
        }
    ).encode()


class ReviewHostTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.speech = root / "voice assets"
        self.speech.mkdir()
        self.question = root / "whisper model.bin"
        self.question.touch()

    def test_all_modules_dispatch_serially_with_only_declared_flags(self):
        capture = Mock(return_value=("ok", b'{"synthetic":true}'))
        with patch.object(host, "_validate", return_value={"synthetic": True}):
            result = host.run(
                "all", self.speech, self.question, edge=True, capture=capture
            )
        self.assertTrue(result["ok"])
        calls = [call.args for call in capture.call_args_list]
        self.assertEqual(len(calls), 18)
        self.assertEqual(
            [command[3] for command, _ in calls],
            [
                "duplex.check_preview_offsets",
                "duplex.check_turns",
                "native.web_control.check_manual_voice",
                "native.web_control.check_choices",
                "native.web_control.check_typed_repair",
                "native.web_control.check_paired_review",
                "native.web_control.driver",
                "sim.check_voice_review",
                "sim.check_manual_voice_review",
                "sim.downloads.check",
                "sim.downloads.check_pointer",
                "sim.downloads.check_voice",
                "sim.downloads.check_document",
                "sim.downloads.check_pause",
                "sim.downloads.check_selected",
                "sim.downloads.check_selected_voice",
                "native.web_control.check_extended_voice",
                "sim.downloads.check_follow_highlight",
            ],
        )
        self.assertEqual(calls[0][0][4:], ["--model", str(self.speech)])
        self.assertEqual(
            calls[1][0][4:],
            ["--model", str(self.speech), "--question-model", str(self.question)],
        )
        self.assertEqual(
            calls[6][0][4:],
            [
                "--verify-voice",
                "--headless",
                "--speech-model",
                str(self.speech),
                "--question-model",
                str(self.question),
                "--edge",
            ],
        )
        for command, timeout in calls:
            self.assertEqual(command[:3], [sys.executable, "-B", "-m"])
            self.assertNotIn("--review-parakeet", command)
            self.assertNotIn("--request", command)
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 180)
        self.assertEqual(calls[12][0][4:], ["--portable", "--edge"])
        self.assertEqual(calls[13][0][4:], ["--portable", "--edge"])
        for index in (3, 4, 5, 9, 10, 14, 17):
            self.assertEqual(calls[index][0][4:], ["--edge"])
        self.assertEqual(calls[16][0][4:], calls[2][0][4:])

    def test_noisy_pause_receipt_requires_safe_review_and_a_valid_digest(self):
        data = json.loads(_browser_receipt("extended"))
        data["pcm_sha256"] = "a" * 64
        self.assertEqual(host._validate("extended", json.dumps(data).encode()), data)
        for changes in (
            {"no_premature_review": False},
            {"late_cancellation": False},
            {"pcm_sha256": "unknown"},
            {"pcm_sha256": "f" * 63},
            {"clicks_before_approval": 1},
            {"clicks_after_approval": True},
            {"pause_ms": 800},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                host._validate("extended", json.dumps({**data, **changes}).encode())

    def test_files_group_requires_neither_speech_nor_office(self):
        capture = Mock(return_value=("ok", b'{"synthetic":true}'))
        with patch.object(host, "_validate", return_value={"synthetic": True}):
            result = host.run("files", None, None, edge=True, capture=capture)
        self.assertTrue(result["ok"])
        self.assertEqual(
            list(result["reports"]), ["downloads", "pointer", "portable", "pause", "selected", "guidance"]
        )
        for call in capture.call_args_list:
            self.assertIn(call.args[0][4:], (["--edge"], ["--portable", "--edge"]))

    def test_failed_child_output_is_redacted_and_other_reports_survive(self):
        steps = tuple(
            step
            for step in host.INTERACTION
            if step.name in ("choices", "typed-repair", "paired-review", "pointer")
        )
        capture = Mock(
            side_effect=[
                ("timeout", b"/secret/timeout/trace"),
                ("ok", b"/secret/malformed/trace"),
                ("ok", b""),
                ("ok", _browser_receipt("pointer")),
            ]
        )
        with patch.dict(host.GROUPS, {"interaction": steps}):
            result = host.run(
                "interaction", self.speech, self.question, capture=capture
            )
        self.assertFalse(result["ok"])
        self.assertEqual(list(result["reports"]), ["pointer"])
        self.assertEqual(
            result["failures"],
            {
                "choices": "timeout",
                "typed-repair": "invalid_report",
                "paired-review": "missing_report",
            },
        )
        self.assertNotIn("secret", json.dumps(result))

    def test_missing_model_does_not_block_model_free_checks(self):
        steps = tuple(
            step for step in host.INTERACTION if step.name in ("manual", "choices")
        )
        capture = Mock(return_value=("ok", _browser_receipt("choices")))
        with patch.dict(host.GROUPS, {"interaction": steps}):
            result = host.run(
                "interaction",
                self.speech,
                self.question.with_suffix(".missing"),
                capture=capture,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(list(result["reports"]), ["choices"])
        self.assertEqual(result["failures"], {"manual": "model_path_unavailable"})
        self.assertEqual(capture.call_count, 1)

    def test_child_output_and_deadline_are_bounded(self):
        for payload, exit_code, expected in (
            (b"X" * 40, 0, "excess_output"),
            (b"{}", 1, "child_exit"),
            (b"{}", subprocess.TimeoutExpired(["local"], 1), "timeout"),
        ):
            with self.subTest(expected=expected):
                child = Mock(stdout=io.BytesIO(payload))
                child.poll.return_value = None
                child.wait.side_effect = [exit_code]
                with (
                    patch.object(host, "_CHILD_BYTES", 20),
                    patch.object(host.subprocess, "Popen", return_value=child) as start,
                    patch.object(host, "_stop") as stop,
                ):
                    self.assertEqual(host._capture(["local"], 1), (expected, b""))
                stop.assert_called_once_with(child)
                self.assertEqual(start.call_args.kwargs["stderr"], subprocess.DEVNULL)
                self.assertEqual(start.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_combined_size_limit_preserves_following_results(self):
        steps = tuple(
            step for step in host.INTERACTION if step.name in ("choices", "pointer")
        )
        capture = Mock(return_value=("ok", b'{"synthetic":true}'))
        validated = [{"synthetic": True, "test_large": "X" * 600}, {"synthetic": True}]
        with (
            patch.dict(host.GROUPS, {"interaction": steps}),
            patch.object(host, "_REPORT_BYTES", 300),
            patch.object(host, "_FAILURE_RESERVE", 0),
            patch.object(host, "_validate", side_effect=validated),
        ):
            result = host.run(
                "interaction", self.speech, self.question, capture=capture
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["failures"], {"choices": "combined_output_limit"})
        self.assertEqual(list(result["reports"]), ["pointer"])
        self.assertLessEqual(len(host._encode(result)), 300)

    def test_wrong_flags_extra_fields_and_unrecognized_cli_args_are_rejected(self):
        receipt = json.loads(_browser_receipt("choices"))
        for changes in ({"no_microphone": False}, {"unrecognized": "/secret/path"}):
            with self.assertRaises(ValueError):
                host._validate("choices", json.dumps({**receipt, **changes}).encode())
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(host.main(["--launch", "/secret/path"]), 2)
        self.assertEqual(
            json.loads(output.getvalue()), {"ok": False, "error": "invalid_arguments"}
        )


if __name__ == "__main__":
    unittest.main()
