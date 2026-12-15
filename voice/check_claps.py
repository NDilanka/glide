"""Measure opt-in clap Stop on generated acoustic controls and local speech fixtures."""

import argparse
import io
import json
import queue
import sys
import threading
import wave
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from .check_hybrid import SyntheticInput, pcm, require
from .claps import ClapPair
from .echo_check import FIXTURES
from .session import VoiceSession
from .speech import _Playback


def scene(
    rate,
    times=(0.31, 0.64),
    *,
    gain=0.44,
    noise=0.00065,
    decay=0.0055,
    second=1.0,
    kind="impact",
    seed=193,
):
    rng = np.random.default_rng(seed)
    out = rng.normal(0, noise, round(rate * (max(times, default=0.6) + 0.34)))
    for i, at in enumerate(times):
        t = np.arange(round(0.09 * rate)) / rate
        envelope = np.exp(-t / decay)
        if kind == "impact":
            signal = rng.normal(size=t.size) * envelope
        elif kind == "knock":
            signal = np.sin(2 * np.pi * 230 * t) * envelope
        elif kind == "beep":
            signal = np.sin(2 * np.pi * 2700 * t) * (t < 0.035)
        elif kind == "tick":
            signal = np.zeros(t.size)
            signal[0] = 1.0
        elif kind == "hiss":
            signal = rng.normal(size=t.size)
        else:
            raise ValueError(kind)
        signal *= gain * (second if i else 1.0) / np.max(np.abs(signal))
        start = round(rate * at)
        out[start : start + len(signal)] += signal
    return np.clip(np.rint(out * 32768), -32768, 32767).astype("<i2").tobytes()


def recognized(rate, data, *, chunk_ms=50, skip=None):
    detector = ClapPair(rate)
    n = round(rate * chunk_ms / 1000) * 2
    for i in range(0, len(data), n):
        at = i / (rate * 2)
        if skip is not None and skip[0] <= at < skip[1]:
            continue
        if detector.accept(data[i : i + n], at):
            return True
    return False


def measure(rate):
    standard = {
        f"gain-{gain}-interval-{gap}": scene(
            rate, times=(0.307, 0.307 + gap), gain=gain, second=0.75
        )
        for gain in (0.08, 0.24, 0.65)
        for gap in (0.23, 0.36, 0.49)
    }
    challenging = {
        "moderate-tail": scene(rate, decay=0.0125),
        "moderate-background": scene(rate, noise=0.0035),
        "moderate-unequal-levels": scene(rate, second=0.45),
        "quiet-over-noise": scene(rate, gain=0.018, noise=0.0017),
        "long-room-tail": scene(rate, decay=0.028),
        "unequal-levels": scene(rate, second=0.16),
        "loud-background": scene(rate, gain=0.5, noise=0.008),
    }
    controls = {
        "single": scene(rate, (0.31,)),
        "rapid": scene(rate, (0.31, 0.42)),
        "far-apart": scene(rate, (0.31, 1.06)),
        "triple-within-pause": scene(rate, (0.31, 0.55, 0.62)),
        "knocks": scene(rate, kind="knock"),
        "two-tones": scene(rate, kind="beep"),
        "keyboard-ticks": scene(rate, kind="tick"),
        "long-hiss": scene(rate, kind="hiss"),
        **{p.stem: pcm(p.stem, rate) for p in sorted(FIXTURES.glob("*.wav"))},
    }
    positives = [name for name, data in standard.items() if recognized(rate, data)]
    misses = [name for name, data in challenging.items() if not recognized(rate, data)]
    false = [name for name, data in controls.items() if recognized(rate, data)]
    pair = scene(rate)
    require(recognized(rate, pair, chunk_ms=17), "irregular chunking lost the pair")
    require(
        not recognized(rate, pair, skip=(0.45, 0.50)), "pair crossed dropped samples"
    )
    require(
        len(positives) == len(standard),
        f"standard synthetic misses: {set(standard) - set(positives)}",
    )
    require(not false, f"control false positives: {false}")
    # Two other impacts with the same acoustic recipe are indistinguishable.
    ambiguous = recognized(rate, scene(rate, times=(0.32, 0.65), seed=821))
    return {
        "rate": rate,
        "standard_hits": len(positives),
        "standard_total": len(standard),
        "challenge_misses": misses,
        "challenge_total": len(challenging),
        "control_false_stops": false,
        "control_total": len(controls),
        "two_other_broadband_impacts_triggered": ambiguous,
    }


def check_session(model, rate):
    data = scene(rate)

    def replay(voice):
        audio = io.BytesIO()
        with wave.open(audio, "wb") as f:
            f.setparams((1, 2, rate, 0, "NONE", "PCM"))
            f.writeframes(data)
        audio.seek(0)
        voice.replay(audio)

    with closing(VoiceSession(model, vocabulary="hybrid")) as voice:
        target = threading.Event()
        voice.arm(target)
        replay(voice)
        require(
            not target.is_set() and voice.events.empty(), "claps enabled by default"
        )
        voice.set_clap_stop(True)
        voice.disarm()
        replay(voice)
        require(voice.events.empty(), "idle claps supplied a command")
        voice.arm(target)
        replay(voice)
        event = voice.events.get_nowait()
        require(
            target.is_set()
            and event.target is target
            and event.clap_stop
            and event.kind == "stop"
            and voice.events.empty(),
            "clap Stop missed or duplicated",
        )
        voice.arm(threading.Event())
        voice.replay(FIXTURES / "stop.wav")
        event = voice.events.get_nowait()
        require(
            event.kind == "stop" and not event.clap_stop,
            "spoken Stop attribution changed",
        )


def check_boundaries(model, rate):
    # Drive the production sounddevice callback in block time. No device opens.
    device = SyntheticInput(rate)
    ack = queue.Queue()
    clock = [10.0]

    def current_time():
        return clock[0]

    with (
        patch("voice.session.time.perf_counter", current_time),
        closing(
            VoiceSession(model, vocabulary="hybrid", echo_suppression=False)
        ) as voice,
    ):
        original = voice._consume

        def observed(*args, **kwargs):
            original(*args, **kwargs)
            ack.put(args[3])

        def feed(data):
            n = rate // 20 * 2
            for i in range(0, len(data), n):
                part = data[i : i + n]
                clock[0] += len(part) / (rate * 2) + 0.000001
                device.callback(part, len(part) // 2, None, False)
                require(
                    ack.get(timeout=5) == part, "capture boundary lost a current frame"
                )

        voice.set_clap_stop(True)
        with (
            patch.dict(sys.modules, {"sounddevice": device}),
            patch.object(voice, "_consume", observed),
        ):
            try:
                target = threading.Event()
                voice.arm(target)
                voice.start(consent=True)
                require(
                    voice.events.get(timeout=10).kind == "ready",
                    "capture startup failed",
                )
                data = scene(rate)
                split = rate  # Half a second, between transients.
                for change in (
                    "new job",
                    "capture gap",
                    "disable and reenable",
                    "active speaker",
                    "speaker tail",
                ):
                    feed(data[:split])
                    if change == "new job":
                        target = threading.Event()
                        voice.arm(target)
                    elif change == "capture gap":
                        device.callback(b"", 0, None, True)
                    elif change == "disable and reenable":
                        voice.set_clap_stop(False)
                        voice.set_clap_stop(True)
                    else:
                        # Playback was cleared before the queued microphone block
                        # arrived. Its DAC end still inhibits the buffered echo.
                        voice._speech._playback = _Playback(
                            -14, None, dac_window=(clock[0] - 0.2, clock[0] + 0.1)
                        )
                        if change == "speaker tail":
                            voice.silence()
                    feed(data[split:])
                    require(
                        not target.is_set() and voice.events.empty(),
                        f"claps crossed {change}",
                    )
                    voice.silence()
                    clock[0] += 0.5
                    voice.arm(target)
                feed(data)
                event = voice.events.get_nowait()
                require(target.is_set() and event.clap_stop, "new pair did not recover")
            finally:
                voice.disable_input()
                with voice._state:
                    capture = voice._capture
                if capture is not None:
                    capture.join(5)
                    require(not capture.is_alive(), "capture did not close")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    for rate in (16000, 44100):
        result = measure(rate)
        check_session(args.model, rate)
        check_boundaries(args.model, rate)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
