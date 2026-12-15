"""Pace generated native-rate microphone blocks into the live capture worker."""

import argparse
import json
import queue
import threading
import time
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from .challenge import _pcm, _resample
from .check_cancel import synth
from .check_hybrid import SyntheticInput
from .echo_check import samples
from .session import VoiceSession


class RetainInvalidQueue(queue.Queue):
    """Model the previous recovery policy, which left invalidated blocks queued."""

    def get_nowait(self):
        raise queue.Empty


def run(model, spotter, rate, stall, retain, phrase):
    device = SyntheticInput(rate)
    blocks = rate // 20
    playback = _pcm(_resample(samples("echo-reference"), 16000, rate) * 0.3)
    speech = _resample(synth(phrase, "awb"), 16000, rate)
    start = rate * 2
    length = max(start + len(speech), len(playback) + rate // 2) + rate * 2
    mic = np.random.default_rng(42).normal(0, 40, (length // blocks + 1) * blocks)
    lag = round(0.073 * rate)
    mic[lag : lag + len(playback)] += 0.62 * playback
    mic[start : start + len(speech)] += speech * 0.24
    mic = _pcm(mic)
    options = {
        "vocabulary": "catalog",
        "diagnostics": True,
        "spotter_model": spotter,
        "codeword_stop": True,
    }
    legacy = SimpleNamespace(
        Queue=RetainInvalidQueue,
        Empty=queue.Empty,
        Full=queue.Full,
        SimpleQueue=queue.SimpleQueue,
    )
    target = threading.Event()
    done = threading.Event()
    with (
        patch.multiple(
            "sounddevice",
            query_devices=device.query_devices,
            RawInputStream=device.RawInputStream,
        ),
        patch("voice.session.queue", legacy) if retain else nullcontext(),
        closing(VoiceSession(model, **options)) as voice,
    ):
        consume = voice._consume
        first = True

        def wrapped(*args, **kwargs):
            nonlocal first
            if first and stall:
                first = False
                time.sleep(stall)
            consume(*args, **kwargs)
            if kwargs["captured_at"] >= last_at - 0.004:
                done.set()

        with patch.object(voice, "_consume", wrapped):
            voice.arm(target)
            voice.start(consent=True)
            ready = voice.events.get(timeout=15)
            if ready.kind != "ready":
                raise RuntimeError(ready.text)
            origin = time.perf_counter() + 0.05
            last_at = origin + (len(mic) - blocks) / rate
            callback_late = 0
            for index in range(0, len(mic), blocks):
                at = origin + index / rate
                expected = at + 0.05
                time.sleep(max(0, expected - time.perf_counter()))
                now = time.perf_counter()
                callback_late = max(callback_late, now - expected)
                speaker = playback[index : index + blocks]
                if speaker.size:
                    voice._reference.append(speaker.tobytes(), rate, 1, at)
                device.callback(
                    mic[index : index + blocks].tobytes(),
                    blocks,
                    SimpleNamespace(inputBufferAdcTime=at, currentTime=now),
                    False,
                )
            if not done.wait(2):
                raise RuntimeError("Capture worker failed to drain the final block.")
            d = voice.diagnostics()
            hit = target.is_set()
            event = voice.events.get_nowait() if hit else None
            result = {
                "rate": rate,
                "stall_ms": round(stall * 1000),
                "retain_invalid_queue": retain,
                "source": phrase,
                "stop": hit,
                "codeword_stop": bool(event and event.codeword_stop),
                "frames": d.frames,
                "gaps": d.gaps,
                "queue_full_gaps": d.queue_full_gaps,
                "max_worker_ms": d.max_worker_ms,
                "max_queue_wait_ms": d.max_queue_wait_ms,
                "max_simulated_callback_late_ms": round(1000 * callback_late),
            }
            worker = voice._capture
            voice.disable_input()
            worker.join(timeout=3)
            return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path, required=True)
    parser.add_argument("--rate", type=int, choices=(16000, 44100), default=44100)
    parser.add_argument("--stall-ms", type=int, choices=(0, 1200), default=0)
    parser.add_argument("--retain-invalid-queue", action="store_true")
    parser.add_argument("--control", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                args.model,
                args.spotter_model,
                args.rate,
                args.stall_ms / 1000,
                args.retain_invalid_queue,
                "red panel" if args.control else "red panda",
            )
        )
    )
