import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from eval import audit_voice_action as audit
from eval import transcription_pairs as scoring
from eval.test_audit_voice_action import receipt


def _set_totals(data):
    rows = data["trials"]
    data["summary"] = {
        "all": audit._counts(rows),
        "positive": audit._counts([row for row in rows if row["positive"]]),
        "control": audit._counts([row for row in rows if not row["positive"]]),
    }


def _write_pair(directory, name, before, after):
    paths = (directory / f"{name}-old.json", directory / f"{name}-new.json")
    for path, data in zip(paths, (before, after), strict=True):
        path.write_text(json.dumps(data), encoding="utf-8")
    return paths


class TranscriptionPairsTests(unittest.TestCase):
    def test_exact_mcnemar_two_sided_with_ties(self):
        for gains, losses, expected in (
            (0, 0, 1.0),
            (2, 2, 1.0),
            (0, 3, 0.25),
            (6, 1, 0.125),
            (1, 6, 0.125),
        ):
            self.assertEqual(scoring.exact_mcnemar(gains, losses), expected)

    def test_scores_both_receipt_sizes_and_lists_changed_trials(self):
        old = receipt()
        for row in old["trials"][:2]:
            row["exact_words"] = True
        new = copy.deepcopy(old)
        new["trials"][0]["exact_words"] = False
        new["trials"][2].update(exact_words=True, correct_final=True, accepted=True)
        new["trials"][2]["abstained"] = False
        new["trials"][3]["exact_words"] = True
        new["trials"][-1].update(
            wrong_label=True,
            accepted=True,
            previewed=True,
            wrong_preview=True,
            abstained=False,
        )
        old_transfer = receipt(audit.TRANSFER_GROUPS)
        old_transfer.update(pcm_sha256="1" * 64, card_pixels_sha256="2" * 64)
        new_transfer = copy.deepcopy(old_transfer)
        for row in new_transfer["trials"][:4]:
            row["exact_words"] = True

        for data in (old, new, old_transfer, new_transfer):
            _set_totals(data)
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pairs = [
                _write_pair(directory, "first", old, new),
                _write_pair(directory, "second", old_transfer, new_transfer),
            ]
            result = scoring.score_pairs(pairs)
        self.assertEqual(result["pairs"][0]["exact_gain_cases"], [3, 4])
        self.assertEqual(result["pairs"][0]["exact_loss_cases"], [1])
        self.assertEqual(result["overall"]["trials"], 40)
        self.assertEqual(result["overall"]["exact_gains"], 6)
        self.assertEqual(result["overall"]["exact_losses"], 1)
        self.assertEqual(result["overall"]["exact_mcnemar_p"], 0.125)
        self.assertEqual(
            result["overall"]["after"],
            {
                "exact_words": 7,
                "correct_finals": 1,
                "wrong_finals": 1,
                "wrong_previews": 1,
                "abstentions": 38,
            },
        )
        self.assertEqual(result["overall"]["before"]["exact_words"], 2)
        self.assertEqual(result["overall"]["before"]["abstentions"], 40)

    def test_rejects_pair_metadata_and_hash_mismatches(self):
        old = receipt()
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            other = _write_pair(directory, "other", old, old)
            for message, changes in (
                ("paired hashes differ", {"whisper_sha256": "1" * 64}),
                ("paired trial metadata differs", {}),
                ("unexpected holdout trial fields", {"raw_transcript": "unexpected"}),
            ):
                with self.subTest(message=message):
                    new = copy.deepcopy(old)
                    if message == "paired hashes differ":
                        new.update(changes)
                    elif changes:
                        new["trials"][0].update(changes)
                    else:
                        new["trials"][0]["clip_ms"] += 50
                    pair = _write_pair(directory, "mismatch", old, new)
                    with self.assertRaisesRegex(ValueError, message):
                        scoring.score_pairs([pair, other])

    def test_rejects_repeated_audio_and_same_corpus_across_hosts(self):
        old = receipt()
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pair = _write_pair(directory, "first", old, old)
            with self.assertRaisesRegex(ValueError, "at least two"):
                scoring.score_pairs([pair])
            with self.assertRaisesRegex(ValueError, "duplicate"):
                scoring.score_pairs([pair, pair])

            second_host = copy.deepcopy(old)
            second_host["pcm_sha256"] = "1" * 64
            second_host["trials"][0]["clip_ms"] += 50
            repeated = _write_pair(directory, "second", second_host, second_host)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                scoring.score_pairs([pair, repeated])


if __name__ == "__main__":
    unittest.main()
