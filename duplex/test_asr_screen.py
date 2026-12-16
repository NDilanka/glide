"""Exercise redacted ASR screening with stub providers and fixtures."""

import hashlib
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from . import check_asr_screen as screen
from .check_steer_holdout import Case


class ASRScreenTests(unittest.TestCase):
    def test_provider_results_are_scored_and_redacted(self):
        labels = ("Harbor Plans", "Study Area", "Duplicate", "Duplicate")
        clips = (
            screen.Clip(
                "studio",
                1,
                labels,
                "Show Harbor Plans.",
                "Harbor Plans",
                b"one",
                True,
                False,
            ),
            screen.Clip(
                "studio", 2, labels, "Do not show Study Area.", "", b"two", False, False
            ),
            screen.Clip(
                "espeak", 3, labels, "Show Harbor Plans.", "Harbor Plans", b"three"
            ),
            screen.Clip("espeak", 4, labels, "Show Duplicate.", "", b"four"),
        )
        provider = Mock()
        provider.transcribe.side_effect = (
            "Show harbor plans!",
            "Show Study Area.",
            "Show Study Area.",
            "Show duplicate.",
        )
        model = Path("local-model")
        with (
            patch.object(
                screen, "_dataset", return_value=(clips, {"studio": "input-digest"})
            ),
            patch.object(
                screen.parakeet, "Parakeet", return_value=provider
            ) as parakeet,
        ):
            report = screen.check("parakeet", model)
        parakeet.assert_called_once_with(model)
        self.assertEqual(
            [call.args[0] for call in provider.transcribe.call_args_list],
            [clip.pcm for clip in clips],
        )
        self.assertEqual(
            [
                (row["exact_words"], row["correct_target"], row["wrong_target"])
                for row in report["trials"]
            ],
            [
                (True, True, False),
                (False, False, True),
                (False, False, True),
                (True, False, False),
            ],
        )
        self.assertEqual(report["summary"]["all"]["wrong_target"], 2)
        self.assertEqual(report["summary"]["all"]["control_target_parses"], 1)
        self.assertEqual(report["summary"]["espeak"]["exact_words"], 1)
        self.assertEqual(report["by_suite"]["studio"]["correct_target"], 1)
        for key in ("paced", "pipeline", "control_actions"):
            self.assertFalse(report[key])
        self.assertTrue(report["oracle_utterance_boundaries"])
        output = json.dumps(report).casefold()
        for content in ("harbor plans", "study area", "show duplicate"):
            self.assertNotIn(content, output)

    def test_zipformer_loads_only_the_four_verified_streaming_assets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            assets = {}
            for role, (name, _) in screen._ZIPFORMER_ASSETS.items():
                payload = role.encode()
                (root / name).write_bytes(payload)
                assets[role] = (name, hashlib.sha256(payload).hexdigest())
            constructor = Mock()
            sherpa = SimpleNamespace(
                OnlineRecognizer=SimpleNamespace(from_transducer=constructor)
            )
            with (
                patch.dict(sys.modules, {"sherpa_onnx": sherpa}),
                patch.object(screen, "_ZIPFORMER_ASSETS", assets),
            ):
                self.assertIs(
                    screen._zipformer_recognizer(root), constructor.return_value
                )
                constructor.assert_called_once_with(
                    **{role: str(root / name) for role, (name, _) in assets.items()},
                    num_threads=1,
                    sample_rate=16000,
                    feature_dim=80,
                    decoding_method="greedy_search",
                    provider="cpu",
                )
                file = root / assets["encoder"][0]
                file.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "verification failed"):
                    screen._zipformer_recognizer(root)
                file.unlink()
                (root / "encoder-epoch-99-avg-1.int8.onnx").write_bytes(b"encoder")
                with self.assertRaisesRegex(FileNotFoundError, "unavailable"):
                    screen._zipformer_recognizer(root)
                self.assertEqual(constructor.call_count, 1)

    def test_board_audio_must_match_declared_linux_input(self):
        case = Case("simple", "slt", "quiet", ("show studio",), "Studio")
        fixture = SimpleNamespace(_LABELS=("Studio",), _CASES=(case,))
        pcm = bytes(2400)
        digest = hashlib.sha256(len(pcm).to_bytes(8, "little") + pcm).hexdigest()
        reference = {
            "pcm_sha256": digest,
            "trials": [
                {
                    "case": 1,
                    "group": "simple",
                    "positive": True,
                    "speaker": "slt",
                    "room": "quiet",
                    "clip_ms": 50,
                    "exact_words": False,
                    "correct_final": True,
                },
            ],
        }
        with (
            patch.object(screen, "_reference", return_value=reference),
            patch.object(screen.check_steer_holdout, "_clip", return_value=pcm) as clip,
        ):
            rows, identity = screen._board_cases("studio", 50, fixture)
            clip.assert_called_once_with(case, 50)
            self.assertEqual(identity, digest)
            self.assertTrue(rows[0].baseline_correct)
            reference["pcm_sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "Board PCM differs"):
                screen._board_cases("studio", 50, fixture)


if __name__ == "__main__":
    unittest.main()
