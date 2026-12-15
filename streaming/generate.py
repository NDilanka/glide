"""Isolated CPU GGUF command producer, deliberately without a controller."""

import json
import sys
import time
from pathlib import Path

GRAMMAR = r"""
root ::= click "\n" click "\n" click "\n" "{\"end\":true}" "\n"
click ::= "{\"click_label\":\"" label "\"}"
label ::= "Files" | "Notes" | "Quartz" | "Coral" | "Pin" | "Archive"
"""
REQUESTS = {
    "complete": "1. click_label Notes\n2. click_label Quartz\n3. click_label Pin\n4. end",
    "cancel": "1. click_label Notes\n2. click_label Quartz\n3. click_label Pin\n4. end",
    "wrong-label": "1. click_label Notes\n2. click_label Coral\n3. click_label Pin\n4. end",
}


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "language"))
    from planner import LocalModel

    if "--wait" in sys.argv and sys.stdin.buffer.readline(8) != b"begin\n":
        raise ValueError("missing start signal")
    model = LocalModel(sys.argv[1])
    prompt = (
        "<|im_start|>system\nGenerate the requested click_label commands in order, "
        "one JSON object per line. Finish with an end object.<|im_end|>\n"
        f"<|im_start|>user\n{REQUESTS[sys.argv[2]]}<|im_end|>\n<|im_start|>assistant\n"
    )
    for packet in model.llm(
        prompt,
        grammar=model.grammar.from_string(GRAMMAR, verbose=False),
        max_tokens=96,
        stream=True,
        temperature=0,
        stop=["<|im_end|>"],
    ):
        choice = packet["choices"][0]
        if choice["finish_reason"] == "length":
            raise ValueError("generation exceeded token budget")
        if choice["text"]:
            print(
                json.dumps(["chunk", time.monotonic_ns(), choice["text"]]), flush=True
            )
    print(json.dumps(["eos", time.monotonic_ns(), ""]), flush=True)


if __name__ == "__main__":
    main()
