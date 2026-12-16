"""Replay an independent synthetic corpus on a recipe organizer screen."""

import argparse
import json
import os
from pathlib import Path

from . import check_steer_transfer as runner
from .check_steer_holdout import Case

_SEED = 1059
_DUPLICATE = "Collections"
_LABELS = (
    "Grocery List",
    "Favorites",
    "Meal Plan",
    _DUPLICATE,
    "Pantry",
    "Recipe Box",
    "Serving Size",
    "Cooking Timer",
    _DUPLICATE,
    "Ingredients",
)
_CASES = (
    Case("simple", "kal", "room", ("can you highlight the pantry for me",), "Pantry"),
    Case("simple", "kal", "quiet", ("find my recipe box",), "Recipe Box"),
    Case("simple", "awb", "fan", ("point me to my favorites",), "Favorites"),
    Case(
        "alternate",
        "kal",
        "fan",
        ("where do i look for the serving size",),
        "Serving Size",
    ),
    Case(
        "alternate",
        "slt",
        "quiet",
        ("do you see where the cooking timer is",),
        "Cooking Timer",
    ),
    Case(
        "repair",
        "kal",
        "quiet",
        ("show the meal plan", "sorry i was looking for ingredients"),
        "Ingredients",
        "Meal Plan",
        390,
    ),
    Case(
        "repair",
        "rms",
        "room",
        ("locate the recipe box", "no the grocery list please"),
        "Grocery List",
        "Recipe Box",
        645,
    ),
    Case(
        "repair",
        "kal",
        "fan",
        ("where is the pantry", "actually show me the meal plan"),
        "Meal Plan",
        "Pantry",
        530,
    ),
    Case("ambiguous", "kal", "room", ("can you show me collections",)),
    Case("ambiguous", "rms", "fan", ("find the pantry or maybe the grocery list",)),
    Case(
        "negation",
        "kal",
        "quiet",
        ("show me the recipe box", "actually leave it i found it"),
        pause_ms=680,
    ),
    Case("negation", "kal", "fan", ("you can skip showing the ingredients",)),
    Case(
        "nearby",
        "slt",
        "room",
        ("she wanted to know where the serving size is",),
    ),
    Case(
        "nearby",
        "kal",
        "fan",
        ("this meal plan should cover the whole week",),
        nearby="find the cooking timer for me",
    ),
    Case("absent", "awb", "quiet", ("is there a nutrition chart on this page",)),
    Case("action", "kal", "quiet", ("open the recipe box after you find it",)),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "tessdata", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()

    # Native decoder and synthesis errors can contain model paths or speech text.
    stderr = os.dup(2)
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
            report = runner.check(
                args.model,
                args.tessdata,
                args.question_model,
                labels=_LABELS,
                duplicate=_DUPLICATE,
                cases=_CASES,
                seed=_SEED,
            )
    except Exception:  # noqa: BLE001
        print('{"check_failure":"steering_fresh"}')
        return 1
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
