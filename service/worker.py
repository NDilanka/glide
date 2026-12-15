"""One isolated GGUF inference process. The parent owns its lifetime."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from language.planner import LocalModel, Refuse, clauses, plan


def steps(text, model):
    if (
        not isinstance(text, str)
        or not 1 <= len(text.strip()) <= 640
        or not text.isprintable()
        or "<|" in text
        or "|>" in text
    ):
        raise Refuse("Provide one short, printable instruction")
    parts = list(clauses(text.strip()))
    if not 1 <= len(parts) <= 4 or not all(parts):
        raise Refuse("Specify up to four complete actions")
    seen = []
    for part in parts:
        actions = plan(part, model, explicit_action=True)
        if len(actions) != 1:
            raise Refuse("Specify one complete operation per clause")
        action = actions[0]
        if action in seen:
            raise Refuse("Duplicate operation")
        seen.append(action)
        yield action


def main():
    text = json.loads(sys.stdin.buffer.readline(8193))
    model = LocalModel(Path(sys.argv[1]))
    try:
        for action in steps(text, model):
            print(json.dumps({"action": action}), flush=True)
        print('{"done": true}', flush=True)
    except Refuse as exc:
        print(json.dumps({"clarify": str(exc)}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ImportError, ValueError, RuntimeError) as error:
        print(f"Local planner unavailable ({type(error).__name__})", file=sys.stderr)
        raise SystemExit(1)
