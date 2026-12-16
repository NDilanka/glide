"""Hold a speculative pass through a correction, cancellation and Stop."""

import argparse
import hashlib
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep

from .check_steer_holdout import Case, _clip
from .check_turns import LABELS
from .review_stream import ReviewStream
from .steer_verify import Verifier
from .stream_types import Scene


class BlockFirst:
    def __init__(self, verifier):
        self.verifier = verifier
        self.release = Event()
        self.entered = Event()
        self.lengths = []
        self.expired = False

    def verify(self, pcm, labels):
        self.lengths.append(len(pcm))
        if len(self.lengths) == 1:
            self.entered.set()
            if not self.release.wait(15):
                self.expired = True
                return "", ""
        return self.verifier.verify(pcm, labels)


def trial(model, verifier, kind):
    blocked = BlockFirst(verifier)
    stream = ReviewStream(model, blocked, consent=True)
    stream.scene(Scene(1, b"generated", LABELS))
    cancel = kind == "cancel"
    phrase = "actually never mind" if cancel else "actually the toolbar"
    case = Case(
        "test",
        "slt",
        "quiet",
        ("show the menu", phrase),
        "" if cancel else "Toolbar",
        "Menu",
        650,
    )
    pcm = _clip(case, 770)
    events = []
    try:
        for start in range(0, len(pcm), 2400):
            stream.audio(pcm[start : start + 2400])
            events.extend(stream.poll())
        if not blocked.entered.wait(2) or not blocked.lengths[0] < len(pcm):
            raise RuntimeError("No speculative decode.")
        prefix = stream._job
        before_release = sum(e.kind == "end" for e in events)
        if kind == "stop":
            stream.interrupt()
        blocked.release.set()
        prefix.result(timeout=20)
        deadline = monotonic() + 20
        while True:
            events.extend(stream.poll())
            if kind == "stop" or any(e.kind == "end" for e in events):
                break
            if monotonic() >= deadline:
                raise TimeoutError("No end of turn.")
            sleep(0.01)
        if blocked.expired:
            raise TimeoutError("Speculative pass expired.")
        finals = [e.text for e in events if e.kind == "final"]
        ends = sum(e.kind == "end" for e in events)
        suggestions = sum(e.kind == "suggest" for e in events)
        return {
            "case": kind,
            "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
            "decode_ms_of_audio": [n // 48 for n in blocked.lengths],
            "final_count": len(finals),
            "end_count": ends,
            "ends_before_release": before_release,
            "suggestions": suggestions,
            "passed": finals == (["Toolbar"] if kind == "repair" else [])
            and ends == (before_release if kind == "stop" else 1)
            and not suggestions
            and (kind != "stop" or len(blocked.lengths) == 1),
        }
    finally:
        blocked.release.set()
        stream.close()


def main():
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--question-model", required=True, type=Path)
    args = parser.parse_args()
    SetLogLevel(-2)
    model = Model(str(args.model.resolve()))
    verifier = Verifier(args.question_model)
    rows = [trial(model, verifier, kind) for kind in ("repair", "cancel", "stop")]
    print(
        json.dumps(
            {
                "synthetic": True,
                "paced": False,
                "vosk_sha256": model_digest(args.model),
                "whisper_sha256": model_digest(args.question_model),
                "trials": rows,
            }
        )
    )
    return int(not all(r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
