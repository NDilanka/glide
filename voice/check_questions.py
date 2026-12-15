"""Compare two preroll lengths against identical local synthetic questions."""

import argparse
import json
import platform
from pathlib import Path

from .activity import SpeechActivity
from .followup import Followup
from .test_followup import synthesize_question


def check(model):
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    engine = Model(str(model))
    rate = 16000
    block = rate // 20 * 2
    rows = []
    for phrase in (
        "what is on the screen",
        "where is the menu",
        "can you read the text",
        "what is the time",
    ):
        for speaker in ("slt", "awb", "rms", "kal"):
            pcm = synthesize_question(rate, phrase, speaker)
            detector = SpeechActivity()
            onset = next(
                (
                    i
                    for i in range(0, len(pcm) - block + 1, block)
                    if detector.feed(pcm[i : i + block], rate)
                ),
                None,
            )
            row = {"question": phrase, "speaker": speaker, "onset": onset is not None}
            for duration in (500, 1000):
                answer = None
                if onset is not None:
                    decoder = Followup(engine, rate)
                    start = max(0, onset + block - duration * rate // 500)
                    for i in range(start, len(pcm) - block + 1, block):
                        answer = decoder.feed(pcm[i : i + block])
                        if decoder.expired:
                            break
                row[f"preroll_{duration}_ms"] = (
                    "exact"
                    if answer == phrase
                    else "different"
                    if answer
                    else "rejected"
                )
            rows.append(row)
    return {
        "platform": platform.system(),
        "synthetic": True,
        "rate": rate,
        "trials": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    print(json.dumps(check(parser.parse_args().model), indent=2))
