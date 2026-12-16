import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_review as review
from eval import audit_voice_action as voice
from eval.test_audit_turns import paced_receipt
from eval.test_audit_voice_action import receipt as replay_receipt


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _summary(data):
    rows = data["trials"]
    data["summary"] = {
        "all": voice._counts(rows),
        "positive": voice._counts([row for row in rows if row["positive"]]),
        "control": voice._counts([row for row in rows if not row["positive"]]),
    }


def _manual(flags, **fields):
    return {
        **dict.fromkeys(flags, True),
        "browser_version": "1.2.3.4",
        "pause_ms": 2500,
        "finish_to_review_ms": 1400,
        "clicks_before_approval": 0,
        **fields,
    }


def _attended():
    return {
        **dict.fromkeys(
            (
                "started",
                "waiting_permission",
                "listening",
                "audio_opened",
                "reviewed",
                "matched",
                "approved",
                "verified",
                "speech",
                "final",
                "end",
            ),
            True,
        ),
        **dict.fromkeys(
            (
                "synthetic",
                "stopped",
                "expired",
                "permission_denied",
                "focus_changed",
                "capture_failed",
                "request_expired",
                "direct_cue",
                "preview",
                "suggest",
                "error",
                "gap",
            ),
            False,
        ),
        "listen_to_review_ms": 3400,
    }


def _fixtures(root):
    directory = root / "review"
    directory.mkdir()
    phrases = root / "phrases"
    phrases.mkdir()
    _write(directory / "attended-repair-windows.json", _attended())
    for host_index, host in enumerate(review.HOSTS):
        _write(
            directory / f"manual-{host}.json",
            _manual(review.MANUAL_FLAGS, clicks_after_approval=1),
        )
        _write(
            directory / f"manual-vale-{host}.json",
            _manual(review.MANUAL_VALE_FLAGS, approved_clicks=1, downloads=0),
        )
        _write(directory / f"paced-{host}.json", paced_receipt(False))
        _write(
            directory / f"journal-{host}.json",
            {
                **dict.fromkeys(
                    (*voice.JOURNAL_FLAGS, "paused_correction", "paused_veto"), True
                ),
                "browser_version": "1.2.3.4",
                "clicks_before_approval": 0,
                "clicks_after_approval": 1,
            },
        )
        _write(
            directory / f"vale-{host}.json",
            {
                **dict.fromkeys(
                    (
                        "synthetic",
                        "ambiguous_notes_excluded",
                        "tracks_stopped",
                        "unchanged_before_run",
                        "only_coral_pinned",
                        "files_untouched",
                    ),
                    True,
                ),
                "browser_version": "1.2.3.4",
                "setup_clicks": 2,
                "approved_clicks": 1,
                "downloads": 0,
            },
        )
        for index, suite in enumerate(review.SUITES, 1):
            groups = (
                voice.TRANSFER_GROUPS
                if suite in review.TRANSFER_SUITES
                else voice.GROUPS
            )
            before = replay_receipt(groups)
            before["card_pixels_sha256"] = f"{index:064x}"
            before["pcm_sha256"] = f"{index + host_index * 10:064x}"
            after = copy.deepcopy(before)
            accepted = {
                "accepted": True,
                "correct_final": True,
                "abstained": False,
                "exact_words": True,
            }
            before["trials"][0].update(accepted)
            after["trials"][1].update(accepted)
            after["trials"][0]["exact_words"] = True
            after["trials"][-1].update(previewed=True, wrong_preview=True)
            _summary(before)
            _summary(after)
            baseline = (
                directory / f"fresh-old-{host}.json"
                if suite == "fresh"
                else phrases / f"{suite}-new-{host}.json"
            )
            _write(baseline, before)
            _write(directory / f"{suite}-new-{host}.json", after)
    return directory


class ReviewAuditTests(unittest.TestCase):
    def test_reconciles_six_pairs_per_host_and_characterizes_misses(self):
        with TemporaryDirectory() as temporary:
            directory = _fixtures(Path(temporary))
            result = review.audit(directory)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["checks"]), 11)
        self.assertEqual(
            result["checks"]["attended-repair-windows.json"]["successful_repairs"], 1
        )
        for host in review.HOSTS:
            stats = result["replay"][host]
            self.assertEqual(
                [pair["suite"] for pair in stats["pairs"]], list(review.SUITES)
            )
            overall = stats["overall"]
            self.assertEqual(overall["trials"], 120)
            self.assertEqual(overall["exact_gains"], 6)
            self.assertEqual(overall["exact_losses"], 0)
            self.assertEqual(overall["final_gains"], 6)
            self.assertEqual(overall["final_losses"], 6)
            self.assertEqual(overall["after"]["control_previews"], 6)
            self.assertEqual(overall["after"]["missed_targets"], 54)
            self.assertEqual(
                stats["pairs"][0]["after"]["miss_cases"]["abstained"]["exact"], [1]
            )

    def test_wrong_suggestion_and_final_prevent_pass(self):
        with TemporaryDirectory() as temporary:
            directory = _fixtures(Path(temporary))
            path = directory / "fresh-new-linux.json"
            data = json.loads(path.read_text())
            data["trials"][2].update(
                suggested=True, wrong_suggestion=True, abstained=False
            )
            data["trials"][3].update(accepted=True, wrong_label=True, abstained=False)
            _summary(data)
            _write(path, data)
            result = review.audit(directory)
        self.assertFalse(result["ok"])
        self.assertFalse(result["invalid"])
        self.assertEqual(len(result["failures"]), 1)
        after = result["replay"]["linux"]["pairs"][-1]["after"]
        self.assertEqual(after["wrong_suggestions"], 1)
        self.assertEqual(after["wrong_finals"], 1)
        self.assertEqual(after["miss_cases"]["wrong_suggestion"]["inexact"], [3])
        self.assertEqual(after["miss_cases"]["wrong_final"]["inexact"], [4])

    def test_missing_invalid_and_unrelated_receipts_are_separate(self):
        with TemporaryDirectory() as temporary:
            directory = _fixtures(Path(temporary))
            (directory / "studio-new-linux.json").unlink()
            (directory.parent / "phrases" / "unseen-new-windows.json").unlink()
            _write(directory / "locator-unseen-baseline.json", {"ignored": True})
            _write(directory / "offsets-linux.json", {"ignored": True})
            _write(
                directory / "manual-vale-linux.json",
                _manual(review.MANUAL_VALE_FLAGS, approved_clicks=0, downloads=0),
            )
            failed = _attended()
            failed["verified"] = False
            _write(directory / "attended-repair-windows.json", failed)
            result = review.audit(directory)
        self.assertFalse(result["ok"])
        self.assertEqual(
            result["missing"],
            ["review/studio-new-linux.json", "phrases/unseen-new-windows.json"],
        )
        self.assertEqual(
            set(result["invalid"]),
            {"review/manual-vale-linux.json", "review/attended-repair-windows.json"},
        )
        self.assertEqual(len(result["replay"]["linux"]["pairs"]), 5)


if __name__ == "__main__":
    unittest.main()
