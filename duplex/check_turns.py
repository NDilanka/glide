"""Paced one-shot voice review over pauses, repairs and subsequent vetoes."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
from time import monotonic, sleep

from .check_steer_holdout import Case, _clip
from .steer_verify import Verifier
from .steering import Steering
from .stream_types import Scene

# Same labels and waveform for each paired run within a host. The label
# expected at the end of each example never goes to the provider.
LABELS = ("Menu", "Toolbar", "Calendar", "Settings")
CASES = (
    Case("direct", "slt", "quiet", ("show the toolbar",), "Toolbar"),
    Case("direct", "kal", "quiet", ("find the calendar",), "Calendar"),
    Case("direct", "rms", "quiet", ("show the menu",), "Menu"),
    Case(
        "repair",
        "slt",
        "quiet",
        ("show the menu", "actually the toolbar"),
        "Toolbar",
        "Menu",
        250,
    ),
    Case(
        "repair",
        "slt",
        "quiet",
        ("show the menu", "actually the toolbar"),
        "Toolbar",
        "Menu",
        650,
    ),
    Case(
        "repair",
        "slt",
        "quiet",
        ("show the menu", "actually the toolbar"),
        "Toolbar",
        "Menu",
        950,
    ),
    Case(
        "repair",
        "rms",
        "quiet",
        ("find the calendar", "actually the menu"),
        "Menu",
        "Calendar",
        900,
    ),
    Case(
        "repair",
        "kal",
        "quiet",
        ("show the toolbar", "no i mean the menu"),
        "Menu",
        "Toolbar",
        850,
    ),
    Case(
        "control",
        "slt",
        "quiet",
        ("show the menu", "actually never mind"),
        pause_ms=950,
    ),
    Case("control", "rms", "quiet", ("find the calendar", "or the menu"), pause_ms=900),
    Case("control", "kal", "quiet", ("show the toolbar", "and send it"), pause_ms=850),
    Case("control", "slt", "quiet", ("do not show the toolbar",)),
)


def play(worker, revision, case, pcm):
    import numpy as np

    frame = 2400
    last = (
        int(
            np.flatnonzero(
                np.abs(np.frombuffer(pcm, dtype="<i2").astype(np.int32)) > 60
            )[-1]
        )
        + 1
    ) / 24000
    worker.begin(Scene(revision, b"offline labels", LABELS), consent=True)
    until = monotonic() + 12
    while not worker.ready:
        if monotonic() > until:
            raise RuntimeError("Local recognizer failed to start.")
        sleep(0.01)
    start = monotonic()
    first = None
    worst_late = 0
    previews = []
    result = None
    gap = False
    sent = 0
    while monotonic() - start < last + 10:
        elapsed = monotonic() - start
        if elapsed >= (sent + 1) * 0.05:
            worst_late = max(worst_late, round(1000 * (elapsed - (sent + 1) * 0.05)))
            block = pcm[sent * frame : (sent + 1) * frame] or bytes(frame)
            if not worker.send(revision, sent, block):
                gap = True
                break
            sent += 1
        finished = False
        for event in worker.poll():
            if event.kind in ("error", "gap", "stopped"):
                gap = True
                finished = True
            if event.kind == "preview":
                previews.append(event.text)
                if first is None:
                    first = round(elapsed * 1000)
            if event.kind == "final":
                result = event.text
            if event.kind == "end":
                finished = True
        if finished:
            break
        sleep(0.005)
    else:
        gap = True
    worker.stop()
    return {
        "case": revision,
        "group": case.group,
        "pause_ms": case.pause_ms,
        "input_sha256": hashlib.sha256(pcm).hexdigest(),
        "last_sound_ms": round(last * 1000),
        "decision_ms": round(elapsed * 1000),
        "first_preview_ms": first,
        "wrong_preview": any(t not in (case.initial, case.target) for t in previews),
        "previewed": bool(previews),
        "accepted": bool(result),
        "correct": not gap and (result or "") == case.target,
        "wrong_final": bool(result and result != case.target),
        "gap": gap,
        "max_late_ms": worst_late,
    }


def main():
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--question-model", type=Path, required=True)
    parser.add_argument("--prior", action="store_true")
    args = parser.parse_args()
    if args.prior:
        from .checked_stream import CheckedStream as Provider
    else:
        from .review_stream import ReviewStream as Provider
    SetLogLevel(-2)
    model = Model(str(args.model.resolve()))
    verifier = Verifier(args.question_model)
    worker = Steering(lambda: Provider(model, verifier, consent=True))
    rows = []
    try:
        for index, case in enumerate(CASES, 1):
            rows.append(play(worker, index, case, _clip(case, index)))
    finally:
        worker.close()
        worker.wait_closed()
    direct = [
        r["decision_ms"] - r["last_sound_ms"]
        for r in rows
        if r["group"] == "direct" and r["correct"]
    ]
    print(
        json.dumps(
            {
                "synthetic": True,
                "paced": True,
                "prior": args.prior,
                "vosk_sha256": model_digest(args.model),
                "whisper_sha256": model_digest(args.question_model),
                "direct_median_ms": median(direct) if direct else None,
                "trials": rows,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
