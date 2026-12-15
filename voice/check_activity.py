"""Measure acoustic onset detection on synthetic challenge and nuisance recordings."""

import json
import time

import numpy as np

from .activity import SpeechActivity
from .challenge import ROOMS, TRIALS, Trial, _filter, _mix, _pcm, _resample
from .echo_check import samples


def _controls(rate):
    rng = np.random.default_rng(215)
    t = np.arange(2 * rate) / rate
    noise = rng.normal(0, 2200, len(t))
    yield "white noise", noise
    yield "fan noise", np.convolve(noise, np.ones(12) / 4, mode="same")
    yield (
        "mains hum",
        2000 * np.sin(2 * np.pi * 60 * t) + 700 * np.sin(2 * np.pi * 120 * t),
    )
    yield "desk bumps", 11000 * np.exp(-60 * (t % 0.31)) * np.sin(2 * np.pi * 115 * t)
    yield "rattling keys", noise * np.exp(-85 * (t % 0.13))
    # A plucked triad changes note at offsets between capture block boundaries.
    beat = (t / 0.29).astype(int)
    root = np.array([220, 165, 196, 247])[beat % 4]
    phase = 2 * np.pi * np.cumsum(root) / rate
    yield (
        "plucked chords",
        np.exp(-5 * (t % 0.29))
        * sum(
            900 * np.sin(phase * ratio * harmonic) / harmonic
            for ratio in (1, 1.25, 1.5)
            for harmonic in (1, 2, 3)
        ),
    )


def _measure(data, rate, raw, costs):
    detector = SpeechActivity()
    block = 2 * (rate // 20)
    first = None
    for pos in range(0, len(data) - block + 1, block):
        frame = data[pos : pos + block]
        original = raw[pos : pos + block] if raw is not None else None
        before = time.perf_counter_ns()
        onset = detector.feed(frame, rate, raw=original)
        costs.append((time.perf_counter_ns() - before) / 1000)
        if onset and first is None:
            first = round((pos + block) * 500 / rate)
    return first


def _audible_ms(signal, rate):
    # The fixtures include leading silence. Measure onset separately on the
    # isolated near-end track in 10 ms windows before mixing the room audio.
    size = rate // 100
    complete = signal[: len(signal) // size * size].reshape(-1, size)
    levels = np.mean(complete.astype(float) ** 2, axis=1)
    return int(np.flatnonzero(levels >= 180**2)[0]) * 10


def check():
    costs = []
    speech = {}
    controls = {}
    delays = []
    trials = [
        *TRIALS,
        *(Trial(f"echo-{r}", None, r, 700 + i) for i, r in enumerate(ROOMS)),
        Trial("moving-reply", None, "moving", 804, playback="reply"),
        Trial("moving-chatter", None, "moving", 805, playback="chatter"),
    ]
    for trial in trials:
        room = ROOMS[trial.room]
        mic, ref, speaker_rate = _mix(trial, room)
        filtered, _ = _filter(mic, ref, room.rate, speaker_rate)
        onset = _measure(filtered, room.rate, mic.tobytes(), costs)
        if trial.voice:
            isolated = samples(trial.voice)[trial.crop_ms * 16 :] * trial.gain
            start = trial.start_ms + trial.crop_ms + _audible_ms(isolated, 16000)
            assert onset is not None and onset >= start, trial
            delays.append(onset - start)
            speech[trial.name] = onset
        else:
            controls[trial.name] = onset
        if trial.name == "echo-moving":
            controls["echo-moving-filtered-only"] = _measure(
                filtered, room.rate, None, costs
            )
    for rate in (16000, 44100, 48000):
        for name, signal in _controls(rate):
            controls[f"{name}-{rate}"] = _measure(
                _pcm(signal).tobytes(), rate, None, costs
            )
        for name in ("chatter", "dictate", "screen-question", "approval"):
            signal = _resample(samples(name), 16000, rate)
            onset = _measure(_pcm(signal * 0.15).tobytes(), rate, None, costs)
            start = _audible_ms(signal * 0.15, rate)
            assert onset is not None and onset >= start, (name, rate)
            delays.append(onset - start)
            speech[f"quiet-{name}-{rate}"] = onset
    return {
        "synthetic": True,
        "speech_onset_ms": speech,
        "control_onset_ms": controls,
        "control_false_triggers": sum(v is not None for v in controls.values()),
        "near_end_onset_to_trigger_ms": {
            "min": min(delays),
            "median": float(np.median(delays)),
            "max": max(delays),
        },
        "frames": len(costs),
        "detector_p95_us_per_50ms_frame": round(np.percentile(costs, 95), 1),
    }


if __name__ == "__main__":
    result = check()
    print(json.dumps(result, indent=2))
    raise SystemExit(int(bool(result["control_false_triggers"])))
