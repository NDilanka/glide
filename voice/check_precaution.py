"""Measure opt-in near-match halts on the existing interruption replay suites."""

import argparse
import hashlib
import json
from contextlib import closing
from pathlib import Path

from .challenge import _MeasuredSession
from .check_barge import cancel_set, challenges, holdouts, room_variants


class MeasuredPolicy(_MeasuredSession):
    def _stop_locked(self, *args, **flags):
        self.near_halt = flags.get("near_match_halt", False)
        return super()._stop_locked(*args, **flags)


def check(model, spotter, suite):
    create = {
        "challenge": challenges,
        "rooms": room_variants,
        "cancel": cancel_set,
        "holdout": holdouts,
    }[suite]
    totals = [0, 0]
    hits = [[0, 0], [0, 0]]
    near_halts = []
    digest = hashlib.sha256()
    with (
        closing(
            MeasuredPolicy(model, vocabulary="catalog", spotter_model=spotter)
        ) as before,
        closing(
            MeasuredPolicy(
                model, vocabulary="catalog", spotter_model=spotter, near_match_halt=True
            )
        ) as after,
    ):
        for name, intended, pcm, rate in create():
            totals[intended] += 1
            digest.update(pcm)
            after.near_halt = False
            a = before.measure(pcm, rate)
            b = after.measure(pcm, rate)
            hits[0][intended] += a[0]
            hits[1][intended] += b[0]
            if after.near_halt:
                assert b[0] and b[2].startswith("end@")
                near_halts.append(
                    {"case": name, "intended": intended, "before": a[2], "after": b[2]}
                )
    return {
        "suite": suite,
        "pcm_sha256": digest.hexdigest(),
        "commands": totals[1],
        "controls": totals[0],
        "default": {
            "intended_halted": hits[0][1],
            "controls_rejected": totals[0] - hits[0][0],
        },
        "opt_in": {
            "intended_halted": hits[1][1],
            "controls_rejected": totals[0] - hits[1][0],
        },
        "near_match_halts": near_halts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument(
        "--suite", choices=("challenge", "rooms", "cancel", "holdout"), required=True
    )
    args = parser.parse_args()
    print(json.dumps(check(args.model, args.spotter_model, args.suite), indent=2))


if __name__ == "__main__":
    main()
