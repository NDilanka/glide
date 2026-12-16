"""Check paired replay dispatch, fixture identity, and scoring without models."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from . import check_paired_boards as run
from .check_steer_holdout import Case
from .stream_types import Scene, Update


class PairedBoardTests(unittest.TestCase):
    def test_same_stream_and_bytes_for_both_modes(self):
        cases = (
            Case("simple", "slt", "quiet", ("show the harbor map",), "Harbor Map"),
            Case("negation", "slt", "quiet", ("do not show the harbor map",)),
            Case(
                "repair",
                "slt",
                "quiet",
                ("show the schedule", "actually the map"),
                "Map",
                "Schedule",
            ),
        )
        clips = (bytes(2400), b"\x01" * 2400, b"\x02" * 2400)
        meta = [
            {
                "case": index,
                "group": case.group,
                "positive": bool(case.target),
                "speaker": case.speaker,
                "room": case.room,
                "clip_ms": 50,
            }
            for index, case in enumerate(cases, 1)
        ]
        board = run.Board(
            "test",
            Scene(9, b"screen", ("Harbor Map", "Map", "Schedule")),
            cases,
            clips,
            {},
            {"trials": meta},
        )
        primary, paired, model, factory = object(), object(), object(), object()
        speech, end = Update("speech"), Update("end")
        replay = Mock(
            side_effect=[
                [speech, end],
                [speech, Update("final", "Harbor Map"), end],
                [speech, end],
                [speech, Update("suggest", "Harbor Map"), end],
                [speech, Update("final", "Map"), end],
                [speech],
            ]
        )
        before, after = run._replay_board(
            board, model, primary, paired, replay, factory
        )
        for index, (original, switched) in enumerate(
            zip(replay.call_args_list[::2], replay.call_args_list[1::2], strict=True), 1
        ):
            self.assertEqual(original.args[1], primary)
            self.assertEqual(switched.args[1], paired)
            self.assertEqual(original.args[2:], switched.args[2:])
            self.assertEqual(original.args[2].revision, index)
            self.assertIs(original.args[3], clips[index - 1])
            self.assertEqual(original.kwargs, {"stream_factory": factory})
            self.assertEqual(switched.kwargs, original.kwargs)
        result = run._comparison(before, after)
        self.assertEqual(
            result["changed_flags"]["correct_final"], {"gained": [1], "lost": [3]}
        )
        self.assertEqual(
            result["changed_flags"]["wrong_suggestion"], {"gained": [2], "lost": []}
        )
        self.assertEqual(
            result["non_single_end"],
            {"primary": [], "paired": [{"case": 3, "ends": 0}]},
        )
        self.assertEqual(result["paired"]["control"]["abstained"], 0)
        self.assertEqual(result["paired"]["positive"]["missed"], 1)
        self.assertNotIn("Harbor Map", json.dumps(result))

    def test_reference_must_identify_the_same_models_and_inputs(self):
        models = {"vosk_sha256": "vosk", "whisper_sha256": "whisper"}
        fixture = SimpleNamespace(_CASES=())
        for mismatch, message in (
            ("vosk_sha256", "Base models"),
            ("card_pixels_sha256", "screen or PCM"),
            ("pcm_sha256", "screen or PCM"),
        ):
            with self.subTest(mismatch=mismatch):
                reference = {
                    **models,
                    "pcm_sha256": "audio",
                    "card_pixels_sha256": "pixels",
                    mismatch: "unexpected",
                }
                with (
                    patch.object(run.screen, "_BOARDS", (("studio", 850, fixture),)),
                    patch.object(run.screen, "_reference", return_value=reference),
                    patch.object(run, "validate_reference"),
                    patch.object(
                        run, "_card", return_value=(Scene(1, b"screen", ()), "pixels")
                    ),
                    patch.object(
                        run.screen, "_board_cases", return_value=([], "audio")
                    ),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    run._boards(Path("unused"), models)

    def test_shared_card_renderer_uses_each_board_labels(self):
        fixture = SimpleNamespace(
            _LABELS=("Harbor Map", "Duplicates", "Duplicates"), _DUPLICATE="Duplicates"
        )
        tessdata = Path("unused")
        with patch.object(run.screen.check_steer_transfer, "_read_card") as read:
            self.assertIs(run._card("studio", fixture, tessdata), read.return_value)
        read.assert_called_once_with(tessdata, fixture._LABELS, fixture._DUPLICATE)


if __name__ == "__main__":
    unittest.main()
