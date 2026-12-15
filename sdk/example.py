"""Run from the runtime root using python -m sdk.example."""

import argparse
import json

from language.provider import Refuse

from .review import ReviewPlanner


def main():
    parser = argparse.ArgumentParser(
        description="Print a local Glide proposal for review."
    )
    parser.add_argument(
        "instruction", nargs="?", default="Archive Atlas, then pin Fern."
    )
    parser.add_argument("--model", help="Load the reviewed GGUF from this local file")
    args = parser.parse_args()
    try:
        result = ReviewPlanner(args.model).propose(args.instruction)
    except Refuse as error:
        parser.exit(1, f"{error}\n")
    except (OSError, ImportError, ValueError):
        parser.exit(1, "Could not load the configured local model.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
