"""Compare redacted before/after steering receipts using matched synthetic trials."""

import argparse
import json
import sys
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval.audit_steering import count, read_json, require
from eval.audit_voice_action import HASHES, TRANSFER_GROUPS, TRIAL_METADATA, holdout

METRICS = {
    "exact_words": "exact_words",
    "correct_finals": "correct_final",
    "wrong_finals": "wrong_label",
    "wrong_previews": "wrong_preview",
    "abstentions": "abstained",
}


def exact_mcnemar(gains, losses):
    """Return the exact two-sided binomial tail for discordant trial counts."""
    require(count(gains) and count(losses), "invalid discordant counts")
    discordant = gains + losses
    outcomes = 1 << discordant
    tail = sum(comb(discordant, value) for value in range(min(gains, losses) + 1))
    return min(2 * tail, outcomes) / outcomes


def _load(path):
    data = read_json(Path(path).read_text(encoding="utf-8-sig"))
    trials = data.get("trials") if isinstance(data, dict) else None
    if isinstance(trials, list) and len(trials) == 16:
        holdout(data, groups=TRANSFER_GROUPS)
    else:
        holdout(data)
    return data


def _score(before, after):
    require(all(before[key] == after[key] for key in HASHES), "paired hashes differ")
    old_rows, new_rows = before["trials"], after["trials"]
    require(
        len(old_rows) == len(new_rows)
        and all(
            old[key] == new[key]
            for old, new in zip(old_rows, new_rows, strict=True)
            for key in TRIAL_METADATA
        ),
        "paired trial metadata differs",
    )

    gains = []
    losses = []
    for old, new in zip(old_rows, new_rows, strict=True):
        if new["exact_words"] and not old["exact_words"]:
            gains.append(old["case"])
        elif old["exact_words"] and not new["exact_words"]:
            losses.append(old["case"])
    return {
        "hashes": {key: before[key] for key in HASHES},
        "trials": len(old_rows),
        "before": {
            name: before["summary"]["all"][key] for name, key in METRICS.items()
        },
        "after": {name: after["summary"]["all"][key] for name, key in METRICS.items()},
        "exact_gains": len(gains),
        "exact_losses": len(losses),
        "exact_gain_cases": gains,
        "exact_loss_cases": losses,
        "exact_mcnemar_p": exact_mcnemar(len(gains), len(losses)),
    }


def _corpus_signature(data):
    # Flite builds can produce different PCM for the same prompts. Match the
    # card and trial layout without the host-dependent audio durations.
    return (
        data["card_pixels_sha256"],
        tuple(
            tuple(row[key] for key in TRIAL_METADATA if key != "clip_ms")
            for row in data["trials"]
        ),
    )


def score_pairs(pairs):
    """Score at least two distinct (before, after) receipt path pairs."""
    pairs = list(pairs)
    require(len(pairs) >= 2, "supply at least two receipt pairs")
    results = []
    pcm_hashes = set()
    signatures = set()
    for index, (before_path, after_path) in enumerate(pairs, 1):
        try:
            before, after = _load(before_path), _load(after_path)
            result = _score(before, after)
            pcm_hash = before["pcm_sha256"]
            signature = _corpus_signature(before)
            require(
                pcm_hash not in pcm_hashes and signature not in signatures,
                "duplicate synthetic trial set",
            )
        except OSError:
            raise ValueError(f"pair {index}: could not read receipt") from None
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"pair {index}: {exc}") from None
        pcm_hashes.add(pcm_hash)
        signatures.add(signature)
        results.append(result)

    gains = sum(result["exact_gains"] for result in results)
    losses = sum(result["exact_losses"] for result in results)
    return {
        "synthetic": True,
        "statistic": "descriptive exact two-sided McNemar",
        "pairs": results,
        "overall": {
            "trials": sum(result["trials"] for result in results),
            **{
                side: {
                    key: sum(result[side][key] for result in results) for key in METRICS
                }
                for side in ("before", "after")
            },
            "exact_gains": gains,
            "exact_losses": losses,
            "exact_mcnemar_p": exact_mcnemar(gains, losses),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pair",
        action="append",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        required=True,
        help="paired receipt paths, repeat for each independent synthetic set",
    )
    try:
        result = score_pairs(parser.parse_args().pair)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
