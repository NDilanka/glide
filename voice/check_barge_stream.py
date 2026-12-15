"""Push synthetic playback and microphone blocks through the live capture worker."""

import argparse
import json
import queue
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .challenge import ROOMS, TRIALS, _mix
from .check_barge import PriorDecoder
from .check_hybrid import SyntheticInput, require
from .session import VoiceSession
from .speech import _Playback


class PriorSession(PriorDecoder, VoiceSession):
    pass


def run(model, session_type):
    trial = next(t for t in TRIALS if t.name == "reflective-low-level")
    room = ROOMS[trial.room]
    mic, reference, speaker_rate = _mix(trial, room)
    device = SyntheticInput(room.rate)
    consumed = queue.Queue()
    now = 8.0
    clock = SimpleNamespace(perf_counter=lambda: now, monotonic=time.monotonic)
    target = threading.Event()
    options = {"vocabulary": "catalog", "diagnostics": True}
    with (
        patch.dict(sys.modules, {"sounddevice": device}),
        patch("voice.session.time", clock),
        patch("voice.speech.time", clock),
        closing(session_type(model, **options)) as session,
    ):
        original = session._consume

        def consume(*args, **kwargs):
            started = time.perf_counter()
            original(*args, **kwargs)
            consumed.put((time.perf_counter() - started) * 1000)

        with patch.object(session, "_consume", consume):
            session.arm(target)
            session.start(consent=True)
            require(
                session.events.get(timeout=15).kind == "ready", "capture startup failed"
            )
            speaker = session._speech
            speaker._playback = _Playback(
                -14,
                session._reference,
                dac_window=(now, now + len(reference) / speaker_rate),
            )
            block = room.rate // 20
            for index in range(len(mic) // block):
                at = 8.0 + index / 20
                now = at + 0.05
                begin = index * speaker_rate // 20
                ref = reference[begin : begin + speaker_rate // 20]
                if len(ref):
                    session._reference.append(ref.tobytes(), speaker_rate, 1, at)
                chunk = mic[index * block : (index + 1) * block].tobytes()
                device.callback(
                    chunk,
                    block,
                    SimpleNamespace(inputBufferAdcTime=at, currentTime=now),
                    False,
                )
                decode_ms = consumed.get(timeout=10)
                if target.is_set():
                    break
            event = session.events.get_nowait() if target.is_set() else None
            result = {
                "receipt_ms": round((now - 8.0) * 1000) if event else None,
                "interrupted": bool(event and event.speech_interrupted),
                "noise_confirmed": bool(event and event.noise_confirmed),
                "receipt_frame_decode_ms": round(decode_ms, 1) if event else None,
                "gaps": session.diagnostics().gaps,
                "filtered_frames": session.filtered_frames,
            }
            session.disable_input()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    before = run(args.model, PriorSession)
    after = run(args.model, VoiceSession)
    print(json.dumps({"before": before, "after": after}, indent=2))
    require(
        after["interrupted"] and after["gaps"] == 0,
        "missed synthetic live interruption",
    )


if __name__ == "__main__":
    main()
