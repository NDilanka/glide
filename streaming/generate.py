"""Isolated CPU GGUF command producer, deliberately without a controller."""

import json
import sys
import time
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from streaming.gate import NOTES

GRAMMAR = r"""
root ::= click "\n" click "\n" click "\n" "{\"end\":true}" "\n"
click ::= "{\"click_label\":\"" label "\"}"
label ::= "Files" | "Notes" | "Quartz" | "Coral" | "Pin" | "Archive"
"""
GOAL_GRAMMAR = r"""
root ::= ("{\"click_label\":\"Notes\"}\n" select "\n{\"click_label\":\"Pin\"}\n")? "{\"end\":true}\n"
select ::= "{\"click_label\":\"" note "\"}"
note ::= """ + " | ".join(json.dumps(note) for note in NOTES) + "\n"
REQUESTS = {
    "complete": "1. click_label Notes\n2. click_label Quartz\n3. click_label Pin\n4. end",
    "cancel": "1. click_label Notes\n2. click_label Quartz\n3. click_label Pin\n4. end",
    "wrong-label": "1. click_label Notes\n2. click_label Coral\n3. click_label Pin\n4. end",
}
GOAL_SYSTEM = (
    "Translate the user's goal into click_label JSON lines for the offline Notes fixture. "
    f"It has three note titles: {', '.join(NOTES)}. Pinning keeps a note at the top. "
    "For a clear request to pin one named note, open Notes, choose the requested title, "
    "then choose Pin. Write one JSON object per line and finish with the end object. "
    "For other goals, questions, negation or ambiguous targets, emit only the end object.\n"
    "Example in a notebook with a note named Maple.\n"
    "User: Can you keep Maple at the top?\n"
    'Output:\n{"click_label":"Notes"}\n{"click_label":"Maple"}\n{"click_label":"Pin"}\n{"end":true}\n'
)


def validate_request(request):
    if (
        type(request) is not str
        or not 1 <= len(request) <= 400
        or not request.isprintable()
        or not request.strip()
    ):
        raise ValueError("request must contain 1–400 printable characters on one line")
    return request


def main():
    from language.planner import LocalModel

    if "--wait" in sys.argv and sys.stdin.buffer.readline(8) != b"begin\n":
        raise ValueError("missing start signal")
    if sys.argv[2] == "goal":
        request = validate_request(json.loads(sys.stdin.buffer.readline(5000)))
        request = request.replace("<|", "\\u003c|")
        system = GOAL_SYSTEM
        grammar = GOAL_GRAMMAR
    else:
        request = REQUESTS[sys.argv[2]]
        system = (
            "Generate the requested click_label commands in order, "
            "one JSON object per line. Finish with an end object."
        )
        grammar = GRAMMAR
    model = LocalModel(sys.argv[1])
    prompt = (
        f"<|im_start|>system\n{system}<|im_end|>\n"
        f"<|im_start|>user\n{request}<|im_end|>\n<|im_start|>assistant\n"
    )
    for packet in model.llm(
        prompt,
        grammar=model.grammar.from_string(grammar, verbose=False),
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
