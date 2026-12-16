"""Sweep every packet alignment of generated audio through the endpoint rule."""

import json
from concurrent.futures import Future

from .check_steer_holdout import _clip
from .check_turns import CASES
from .review_stream import ReviewStream


def check():
    import numpy as np

    rows = []
    frame = 1200
    for index, case in enumerate(CASES, 1):
        if not case.pause_ms:
            continue
        pcm = np.frombuffer(_clip(case, index), dtype="<i2").astype(np.float64)
        last = int(np.flatnonzero(np.abs(pcm) > 60)[-1])
        power = np.pad(np.cumsum(np.pad(pcm, (frame, 0)) ** 2), (1, 0))
        early = missing = 0
        stream = ReviewStream(None, None, consent=True)
        # Pretend the text has stabilized and the acoustic decoder believes
        # every packet might finish the request. No inference or thread.
        stream._job = Future()
        try:
            for shift in range(frame):
                stream._reset_turn()
                edges = power[frame - shift :: frame]
                rms = np.sqrt(np.maximum(0, np.diff(edges)) / frame)
                for end, level in enumerate(rms, 1):
                    if stream._end_of_turn(level, "find a button", True):
                        early += int(end * frame <= last + shift)
                        break
                else:
                    missing += 1
        finally:
            stream.close()
        rows.append(
            {"case": index, "offsets": frame, "early": early, "missing": missing}
        )
    return {"synthetic": True, "inference": False, "rows": rows}


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
