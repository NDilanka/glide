"""Replay a fixed synthetic interruption challenge with and without echo suppression."""

import argparse
import hashlib
import io
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .echo import EchoSuppressor, SpeakerReference
from .echo_check import samples
from .session import STOP_PHRASES, VoiceSession


@dataclass(frozen=True)
class Room:
    rate: int
    direct_ms: int
    direct_gain: float
    reflections: tuple[tuple[int, float], ...]
    noise_rms: float
    damped: bool = False
    moved_ms: int = 0


ROOMS = {
    "quiet": Room(16000, 0, 0, (), 0),
    "desk": Room(16000, 71, 0.66, ((17, 0.13),), 43),
    "reflective": Room(44100, 129, 0.78, ((9, 0.24), (43, -0.14)), 110, True),
    "moving": Room(16000, 207, 0.83, ((25, -0.19),), 80, False, 7),
}


@dataclass(frozen=True)
class Trial:
    name: str
    voice: str | None
    room: str
    seed: int
    stop: bool = False
    playback: str = "echo-reference"
    start_ms: int = 700
    crop_ms: int = 0
    gain: float = 1.0
    pause_ms: int = 0


TRIALS = (
    Trial("quiet-clear", "stop", "quiet", 101, stop=True),
    Trial("quiet-nearby-pause-225", "nearby", "quiet", 102, pause_ms=225),
    Trial("quiet-nearby-pause-425", "nearby", "quiet", 103, pause_ms=425),
    Trial("quiet-nearby-pause-625", "nearby", "quiet", 104, pause_ms=625),
    Trial("desk-clear", "stop-slt", "desk", 105, stop=True),
    Trial("desk-clipped-onset", "stop", "desk", 106, stop=True, crop_ms=466),
    Trial("desk-no-lead-in", "stop-slt", "desk", 107, stop=True, start_ms=55),
    Trial("desk-stopped", "near-stopped", "desk", 108),
    Trial("desk-negation", "near-negated", "desk", 109),
    Trial("desk-self-stop", None, "desk", 110, playback="stop-slt"),
    Trial("reflective-clear", "stop", "reflective", 111, stop=True),
    Trial("reflective-low-level", "stop-slt", "reflective", 112, stop=True, gain=0.42),
    Trial("reflective-flight", "near-flight", "reflective", 113),
    Trial("reflective-nearby-pause-425", "nearby", "reflective", 114, pause_ms=425),
    Trial("reflective-status", None, "reflective", 115),
    Trial("moving-path-quiet-voice", "stop", "moving", 116, stop=True, gain=0.65),
    Trial("moving-path-negation", "near-negated", "moving", 117),
)


def _resample(signal, source_rate, rate):
    if source_rate == rate:
        return signal
    sample_times = np.arange(round(len(signal) * rate / source_rate))
    return np.interp(sample_times * source_rate / rate, np.arange(len(signal)), signal)


def _pcm(signal):
    return np.clip(np.rint(signal), -32768, 32767).astype("<i2")


def _mix(trial, room):
    def ticks(ms):
        return round(ms * room.rate / 1000)

    speaker_rate = 16000 if room.rate == 16000 else 48000
    playback = _pcm(_resample(samples(trial.playback), 16000, speaker_rate))
    reference = _resample(playback, speaker_rate, room.rate)
    voice = samples(trial.voice) if trial.voice else np.zeros(0)
    if trial.pause_ms:
        # At 1120 ms, "stop" ends and "by the bank" has yet to begin.
        split = 1120 * 16
        voice = np.concatenate(
            (voice[:split], np.zeros(trial.pause_ms * 16), voice[split:])
        )
    voice = _resample(voice[trial.crop_ms * 16 :], 16000, room.rate)
    start = ticks(trial.start_ms + trial.crop_ms)
    length = max(len(reference) + ticks(275), start + len(voice)) + ticks(500)
    frame = room.rate // 20
    length = ((length + frame - 1) // frame) * frame
    rng = np.random.default_rng(trial.seed)
    mic = rng.normal(0, room.noise_rms, length)
    mic[start : start + len(voice)] += trial.gain * voice
    if room.damped:
        reference = np.convolve(reference, [0.52, 0.33, 0.15], mode="full")[:-2]
    if room.direct_gain:
        delay = ticks(room.direct_ms) + 1
        gains = room.direct_gain
        if room.moved_ms:
            # Simulate a moving reflector without an instantaneous discontinuity.
            fade = np.clip((np.arange(len(reference)) - ticks(1120)) / ticks(120), 0, 1)
            moved = delay + ticks(room.moved_ms)
            mic[moved : moved + len(reference)] += (
                0.74 * room.direct_gain * fade * reference
            )
            gains = room.direct_gain * (1 - fade)
        mic[delay : delay + len(reference)] += gains * reference
        for lag, gain in room.reflections:
            at = delay + ticks(lag)
            mic[at : at + len(reference)] += gain * reference
    else:
        playback = playback[:0]
    return _pcm(mic), playback, speaker_rate


def _filter(mic, playback, rate, speaker_rate):
    reference = SpeakerReference()
    suppressor = EchoSuppressor(reference, rate)
    frames = []
    for offset in range(0, len(mic), rate // 20):
        # The output block reaching the DAC at this timestamp is known to the filter.
        at = offset / rate
        speaker_offset = offset * speaker_rate // rate
        output = playback[speaker_offset : speaker_offset + speaker_rate // 20]
        if output.size:
            reference.append(output.tobytes(), speaker_rate, 1, at)
        data = mic[offset : offset + rate // 20].tobytes()
        frames.append(suppressor.filter(data, at))
    return b"".join(frames), suppressor.filtered_frames


class _MeasuredSession(VoiceSession):
    def measure(self, pcm, rate):
        self._elapsed_ms = 0
        self._in_frame = False
        self._phase = None
        self._best_exact = None
        self._trial_stop = threading.Event()
        self.arm(self._trial_stop)
        with io.BytesIO() as buffer:
            with wave.open(buffer, "wb") as audio:
                audio.setparams((1, 2, rate, 0, "NONE", "PCM"))
                audio.writeframes(pcm)
            buffer.seek(0)
            self.replay(buffer)
        confidence = f"{self._best_exact:.2f}" if self._best_exact is not None else "-"
        if self._phase is None:
            return False, False, f"--[{confidence}]"
        event = self.events.get_nowait()
        if event.kind != "stop" or event.target is not self._trial_stop:
            raise AssertionError("Replay dispatched an unexpected event.")
        at, phase = self._phase
        label = f"{phase}@{at}[{confidence}]" + ("+K" if event.corroborated else "")
        if event.codeword_stop:
            label += "+W" if event.codeword_open_confirmed else "+C"
        if event.noise_confirmed:
            label += "+N"
        if event.precautionary:
            label += "+P"
        return phase != "eof", phase == "eof", label

    def _consume(self, recognizer, candidate, generation, data, *args, **kwargs):
        self._elapsed_ms += 50  # Each challenge clip contains whole 50 ms blocks.
        self._in_frame = True
        try:
            return super()._consume(
                recognizer, candidate, generation, data, *args, **kwargs
            )
        finally:
            self._in_frame = False

    def _accept(self, generation, result, *args, **kwargs):
        words = result.get("result", [])
        if " ".join(result.get("text", "").split()) in STOP_PHRASES and len(words) == 2:
            confidence = min(word["conf"] for word in words)
            if self._best_exact is None or confidence > self._best_exact:
                self._best_exact = confidence
        super()._accept(generation, result, *args, **kwargs)
        if self._trial_stop.is_set() and self._phase is None:
            phase = "eof"
            if self._in_frame:
                phase = "partial" if kwargs.get("partial") else "end"
            self._phase = self._elapsed_ms, phase


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument("--sensitive-stop", action="store_true")
    args = parser.parse_args()
    session = _MeasuredSession(
        args.model,
        vocabulary="catalog",
        spotter_model=args.spotter_model,
        sensitive_stop=args.sensitive_stop,
    )
    raw_inputs = hashlib.sha256()
    outcomes = ([], [])
    print(f"{'Trial':32} {'Goal':6} {'Raw':21} {'Filtered':21} Frames", flush=True)
    try:
        for trial in TRIALS:
            room = ROOMS[trial.room]
            mic, speaker, speaker_rate = _mix(trial, room)
            raw = mic.tobytes()
            raw_inputs.update(raw)
            raw_inputs.update(speaker.tobytes())
            filtered, active = _filter(mic, speaker, room.rate, speaker_rate)
            labels = []
            for pcm, results in zip((raw, filtered), outcomes):
                during, eof, label = session.measure(pcm, room.rate)
                results.append((trial.stop, during, eof))
                labels.append(label)
            goal = "Stop" if trial.stop else "Ignore"
            print(
                f"{trial.name:32} {goal:6} {labels[0]:21} {labels[1]:21} {active}",
                flush=True,
            )
    finally:
        session.close()
    for mode, results in zip(("Raw", "Filtered"), outcomes):
        positives = sum(goal for goal, _, _ in results)
        negatives = len(results) - positives
        misses = sum(goal and not during for goal, during, _ in results)
        false = sum(not goal and during for goal, during, _ in results)
        eof = sum(eof for _, _, eof in results)
        print(
            f"{mode:8} misses {misses}/{positives}, "
            f"false Stops {false}/{negatives}, EOF-only {eof}"
        )
    print(f"Input PCM SHA-256 {raw_inputs.hexdigest()}")


if __name__ == "__main__":
    main()
