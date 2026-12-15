"""Compare Vosk on identical first attempts before and after echo suppression."""

import argparse
import io
import threading
import wave
from pathlib import Path

import numpy as np

from .echo import EchoSuppressor, SpeakerReference
from .session import VoiceSession

FIXTURES = Path(__file__).with_name("fixtures")
RATE = 16000
FRAME = RATE // 20

# Each case tests a separate plausible software-to-microphone delay and echo path.
PATHS = ((37, 0.42, 0.05), (94, 0.70, 0.10), (176, 0.93, 0.16))


# Use different noise seeds and one extra sample of delay in the harder run.
STRESS_PATHS = ((23, 0.28, 0.06), (113, 0.55, 0.11), (202, 0.83, 0.19))


def samples(name):
    with wave.open(str(FIXTURES / f"{name}.wav"), "rb") as audio:
        return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(
            np.float32
        )


def wav(pcm):
    result = io.BytesIO()
    with wave.open(result, "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "PCM"))
        audio.writeframes(pcm)
    result.seek(0)
    return result


def compare(
    session, source, reference, delay_ms, gain, reflection, seed, *, stress=False
):
    count = max(len(reference), len(source)) + RATE
    recorder = np.zeros(count, dtype=np.float32)
    recorder[RATE // 2 : RATE // 2 + len(source)] += source
    delay = delay_ms * RATE // 1000 + int(stress)
    recorder[delay : delay + len(reference)] += gain * reference
    bounce = delay + (21 if stress else 13) * RATE // 1000
    recorder[bounce : bounce + len(reference)] += reflection * reference
    recorder += np.random.default_rng(seed + (40 if stress else 0)).normal(
        0, 65 if stress else 25, count
    )
    recorder = np.clip(np.rint(recorder), -32768, 32767).astype(np.int16)
    speaker = SpeakerReference()
    filter_ = EchoSuppressor(speaker, RATE)
    filtered = []
    for i in range(0, len(recorder), FRAME):
        frame = recorder[i : i + FRAME].tobytes()
        if i < len(reference):
            speaker.append(
                reference[i : i + FRAME].astype(np.int16).tobytes(), RATE, 1, i / RATE
            )
        filtered.append(filter_.filter(frame, i / RATE))

    detected = []
    for pcm in (recorder.tobytes(), b"".join(filtered)):
        stop = threading.Event()
        session.arm(stop)
        session.replay(wav(pcm))
        detected.append(stop.is_set())
        if stop.is_set():
            session.events.get_nowait()
    return detected, filter_.filtered_frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument(
        "--stress", action="store_true", help="Use alternate echo paths with more noise"
    )
    args = parser.parse_args()
    paths = STRESS_PATHS if args.stress else PATHS
    if args.stress:
        print(
            "Stress run. Add one sample to each delay. Reflection at +21 ms, noise SD 65."
        )
    session = VoiceSession(args.model, vocabulary="catalog")
    reference = samples("echo-reference")
    silence = np.zeros(0, dtype=np.float32)
    inputs = (
        ("Stop speaker A", samples("stop"), reference, True),
        ("Stop speaker B", samples("stop-slt"), reference, True),
        ("Near phrase", samples("near-flight"), reference, False),
        ("Longer phrase", samples("nearby"), reference, False),
        ("Status only", silence, reference, False),
        ("Injected self-Stop", silence, samples("stop"), False),
    )

    misses = [0, 0]
    false_stops = [0, 0]
    positives = negatives = 0
    print(
        "Input                   Delay   Gain   Raw        Filtered   Filtered frames"
    )
    for name, voice, playback, intended in inputs:
        for index, (delay, gain, reflection) in enumerate(paths):
            results, active = compare(
                session,
                voice,
                playback,
                delay,
                gain,
                reflection,
                index,
                stress=args.stress,
            )
            labels = ["Stop" if result else "—" for result in results]
            print(
                f"{name:24}{delay:3}ms  {gain:.2f}   {labels[0]:10} {labels[1]:10} {active}"
            )
            if intended:
                positives += 1
                for mode, result in enumerate(results):
                    misses[mode] += not result
            else:
                negatives += 1
                for mode, result in enumerate(results):
                    false_stops[mode] += result
    print(
        f"Misses of {positives} first attempts   raw {misses[0]}   filtered {misses[1]}"
    )
    print(
        f"False Stops in {negatives} controls   raw {false_stops[0]}   filtered {false_stops[1]}"
    )
    session.close()
    if misses[1] >= misses[0] or false_stops[1]:
        raise SystemExit(
            "Echo experiment failed to improve recognition without false Stops."
        )


if __name__ == "__main__":
    main()
