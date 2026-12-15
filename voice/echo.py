"""Suppress a correlated, delayed copy of Glide's own speaker audio."""

from collections import deque
from threading import Lock

_REFERENCE_SECONDS = 1.1
_MAX_DELAY_SECONDS = 0.240
_CLOCK_TOLERANCE_SECONDS = 0.025
_LOCK_CORRELATION = 0.57
_TRACK_CORRELATION = 0.34


class SpeakerReference:
    """A bounded PCM buffer populated only by Glide's speaker callback."""

    def __init__(self, *, enabled=True):
        self._lock = Lock()
        self._frames = deque(maxlen=768)
        self._enabled = enabled

    def append(self, pcm, rate, channels, dac_at):
        with self._lock:
            if not self._enabled:
                return
            self._frames.append((dac_at, pcm, rate, channels))
            cutoff = dac_at - _REFERENCE_SECONDS
            while self._frames[0][0] < cutoff:
                self._frames.popleft()

    def samples(self, np, start, count, rate):
        end = start + count / rate
        with self._lock:
            frames = tuple(
                (at, pcm, hz, channels)
                for at, pcm, hz, channels in self._frames
                if at < end and at + len(pcm) / (2 * hz * channels) > start
            )
        if not frames:
            return None
        times = start + np.arange(count) / rate
        reference = np.zeros(count, dtype=np.float32)
        for at, pcm, hz, channels in frames:
            values = np.frombuffer(pcm, dtype=np.int16).reshape(-1, channels)[:, 0]
            left = np.searchsorted(times, at)
            right = np.searchsorted(times, at + len(values) / hz)
            reference[left:right] = np.interp(
                (times[left:right] - at) * hz, np.arange(len(values)), values
            )
        return reference

    def enable(self, enabled):
        with self._lock:
            self._enabled = enabled
            if not enabled:
                self._frames.clear()


def _correlations(np, reference, spoken):
    spoken = spoken - spoken.mean()
    squared = np.concatenate(
        ([0.0], np.cumsum(reference * reference, dtype=np.float64))
    )
    energies = squared[len(spoken) :] - squared[: -len(spoken)]
    mic_energy = np.dot(spoken, spoken)
    return np.correlate(reference, spoken) / np.sqrt(
        np.maximum(1.0, energies * mic_energy)
    )


class EchoSuppressor:
    """Match one delayed speaker path, then subtract its least-squares fit."""

    def __init__(self, reference, rate):
        import numpy as np

        self._np = np
        self._reference = reference
        self._rate = rate
        self._delay_samples = None
        self._gain = None
        self._reflection = None
        self.filtered_frames = 0

    def _subtract(self, mic, reference, delay, template, gain):
        np = self._np
        residual = mic - gain * template
        # Learn a weaker reflection only after removing the direct path.
        lower = max(0, delay - round(self._rate * 0.035))
        upper = delay - round(self._rate * 0.004)
        if lower <= upper:
            scores = _correlations(np, reference[lower : upper + len(mic)], residual)
            candidate = int(np.argmax(np.abs(scores)))
            if abs(float(scores[candidate])) >= _LOCK_CORRELATION:
                offset = lower + candidate
                reflected = reference[offset : offset + len(mic)]
                reflected = reflected - reflected.mean()
                power = float(np.dot(reflected, reflected))
                if power > 64 * len(mic):
                    estimate = float(np.dot(reflected, residual)) / power
                    if 0.02 <= abs(estimate) <= 0.6 * abs(gain):
                        self._reflection = delay - offset, estimate
        if self._reflection is not None:
            lag, reflected_gain = self._reflection
            offset = delay - lag
            if offset >= 0 and abs(reflected_gain) <= 0.6 * abs(gain):
                reflected = reference[offset : offset + len(mic)]
                reflected = reflected - reflected.mean()
                # A stale or uncorrelated reflection cannot remove microphone audio.
                alignment = float(np.dot(residual, reflected))
                power = float(np.dot(reflected, reflected))
                if power and 0.35 <= alignment / (power * reflected_gain) <= 2.5:
                    residual = residual - reflected_gain * reflected
        return residual

    def filter(self, pcm, adc_at):
        np = self._np
        mic = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if not mic.size or np.max(np.abs(mic)) < 16:
            return pcm
        behind = round(self._rate * _MAX_DELAY_SECONDS)
        ahead = round(self._rate * _CLOCK_TOLERANCE_SECONDS)
        reference = self._reference.samples(
            np, adc_at - behind / self._rate, len(mic) + behind + ahead, self._rate
        )
        if reference is None or np.max(np.abs(reference)) < 16:
            self._delay_samples = self._gain = None
            self._reflection = None
            return pcm

        # Decimate only the search. Confirm the best lag and fit at the microphone rate.
        stride = max(1, self._rate // 8000)
        coarse = _correlations(np, reference[::stride], mic[::stride])
        guess = int(np.argmax(np.abs(coarse))) * stride
        lower = max(0, guess - 2 * stride)
        upper = min(len(reference) - len(mic), guess + 2 * stride)
        scores = _correlations(np, reference[lower : upper + len(mic)], mic)
        local = int(np.argmax(np.abs(scores)))
        delay = lower + local
        score = abs(float(scores[local]))
        if score < _TRACK_CORRELATION:
            return pcm

        template = reference[delay : delay + len(mic)]
        template = template - template.mean()
        energy = float(np.dot(template, template))
        if energy < 64 * len(mic):
            return pcm
        gain = float(np.dot(mic, template)) / energy
        if not 0.02 <= abs(gain) <= 4:
            return pcm
        if score >= _LOCK_CORRELATION:
            if self._delay_samples is not None and abs(
                delay - self._delay_samples
            ) > round(self._rate * 0.003):
                self._reflection = None
            self._delay_samples, self._gain = delay, gain
        elif (
            self._delay_samples is None
            or abs(delay - self._delay_samples) > round(self._rate * 0.002)
            or not 0.65 <= gain / self._gain <= 1.35
        ):
            return pcm
        else:
            gain = self._gain

        self.filtered_frames += 1
        residual = self._subtract(mic, reference, delay, template, gain)
        return np.clip(np.rint(residual), -32768, 32767).astype(np.int16).tobytes()
