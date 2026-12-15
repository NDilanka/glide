"""Simulate echo-filtered microphone activity with a silent command decoder.

Measure whether the playback token is cancelled without any job cancellation.
Times use the input sample clock. No microphone, model or audio device is opened.
"""

import json
import platform
import threading
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from .challenge import ROOMS, TRIALS, Trial, _filter, _mix
from .session import VoiceSession, _StopCandidate
from .speech import _Playback


def replay(data, rate, enabled, *, revoked=False):
    recognizer = SimpleNamespace(
        AcceptWaveform=lambda _: False, PartialResult=lambda: '{"partial":""}'
    )
    capture = threading.Event()
    target = threading.Event()
    candidate = _StopCandidate()
    with closing(VoiceSession(vocabulary="catalog", diagnostics=True)) as voice:
        voice.set_yield_on_voice(enabled)
        voice.arm(target)
        generation = voice._generation
        if revoked:
            voice.arm(threading.Event())
        active = voice._speech._playback = _Playback(-14, None, dac_window=(8, 18))
        block = (rate // 20) * 2
        with patch("voice.speech.time.perf_counter", return_value=9):
            for i in range(0, len(data) - block + 1, block):
                voice._consume(
                    recognizer, candidate, generation, data[i : i + block], capture
                )
                assert not target.is_set() and not voice._target.is_set()
                assert voice.events.empty()
                if active.cancelled.is_set():
                    assert enabled and not revoked and not voice.playback_pending()
                    return (i // block + 1) * 50
    return None


def check():
    rows = []
    for t in [
        *TRIALS,
        *(Trial(f"echo-{name}", None, name, 700 + i) for i, name in enumerate(ROOMS)),
    ]:
        room = ROOMS[t.room]
        mic, ref, rate = _mix(t, room)
        data, _ = _filter(mic, ref, room.rate, rate)
        assert replay(data, room.rate, False) is None
        assert replay(data, room.rate, True, revoked=True) is None
        at = replay(data, room.rate, True)
        assert (at is not None) == bool(t.voice), t.name
        start = t.start_ms + t.crop_ms if t.voice else None
        rows.append(
            {
                "case": t.name,
                "rate": room.rate,
                "human_track": bool(t.voice),
                "track_start_ms": start,
                "yield_ms": at,
            }
        )
    loud = np.full(2 * 2205, 1200, dtype="<i2").tobytes()
    assert replay(loud, 44100, True) is None
    assert replay(loud[:4410], 44100, True) is None
    assert replay(bytes(44100), 44100, True) is None
    return {
        "platform": platform.system(),
        "synthetic": True,
        "decoder": "no words",
        "job_stops": 0,
        "default_silences": 0,
        "revoked_silences": 0,
        "dc_rejected": True,
        "trials": rows,
    }


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
