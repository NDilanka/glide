"""Optional isolated GGUF classifier. The only output capability is a decision."""

import json
import sys
from pathlib import Path


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "language"))
    from planner import LocalModel

    model = LocalModel(sys.argv[1])
    for line in sys.stdin:
        state = json.loads(line)
        result = model.infer(
            "Compare the two JSON records. If the records are identical, output proceed. "
            "If they differ, output hold. Examples: expected A, observed A -> proceed. Expected A, observed B -> hold.",
            json.dumps(state),
            'root ::= "proceed" | "hold"',
            8,
        )
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
