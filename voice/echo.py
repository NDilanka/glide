"""Suppress a correlated, delayed copy of Glide's own speaker audio."""

from collections import deque
from threading import Lock

_REFERENCE_SECONDS = 1.1
_MAX_DELAY_SECONDS = 0.240
_CLOCK_TOLERANCE_SECONDS = 0.025
_LOCK_CORRELATION = 0.57
_TRACK_CORRELATION = 0.34
_CONFIDENT = 0.92
_HOLD_SECONDS = 0.8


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
            # A mathematically aligned first sample can precede the frame by
            # a few floating-point ulps when the device clock is converted.
            tolerance = 1e-8
            left = np.searchsorted(times, at - tolerance)
            right = np.searchsorted(times, at + len(values) / hz - tolerance)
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
    if len(spoken) > 1000 and len(energies) > 1000:
        # Only valid lags are needed, so circular wrap never enters the result.
        size = 1 << (len(reference) - 1).bit_length()
        product = (
            np.fft.rfft(reference.astype(np.float64), size)
            * np.fft.rfft(spoken.astype(np.float64), size).conj()
        )
        dots = np.fft.irfft(product, size)[: len(energies)]
    else:
        dots = np.correlate(reference, spoken)
    return dots / np.sqrt(np.maximum(1.0, energies * mic_energy))


class EchoSuppressor:
    """Estimate the direct playback path and an optional weaker reflection."""

    def __init__(self, reference, rate):
        import numpy as np

        self._np = np
        self._reference = reference
        self._rate = rate
        self.filtered_frames = 0
        self._reset()

    def _reset(self):
        self._delay_samples = None
        self._gain = None
        self._reflection = None
        self._stable = 0
        self._matched_at = None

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

    def _joint_fit(self, mic, reference, delay, gain, residual):
        np = self._np
        lag, _ = self._reflection
        if delay >= lag:
            # A reflection can move the correlation peak by one sample.
            # Compare the joint fits around it before storing the path.
            best = np.dot(residual, residual)
            bounce = reference[delay - lag : delay - lag + len(mic)]
            for start in range(
                max(0, delay - 1), min(delay + 1, len(reference) - len(mic)) + 1
            ):
                direct = reference[start : start + len(mic)]
                design = np.column_stack([direct, bounce])
                fit = np.linalg.lstsq(design, mic, rcond=None)[0]
                if abs(fit[0] - gain) < 0.2 * abs(gain) and 0.01 <= abs(
                    fit[1]
                ) <= 0.6 * abs(gain):
                    candidate = mic - design @ fit
                    power = np.dot(candidate, candidate)
                    if power < best:
                        best = power
                        self._delay_samples = start
                        self._gain = float(fit[0])
                        self._reflection = lag + start - delay, float(fit[1])
                        residual = candidate
        return residual

    def _during_overlap(self, mic, reference, pcm):
        """Retain a confirmed short acoustic path when near-end speech dominates."""
        np = self._np
        offset = self._delay_samples
        estimate = reference[offset : offset + len(mic)] * self._gain
        if self._reflection is not None:
            lag, gain = self._reflection
            if offset >= lag:
                estimate = (
                    estimate + reference[offset - lag : offset - lag + len(mic)] * gain
                )
        energy = float(np.dot(estimate, estimate))
        # Differencing reduces the influence of sustained vowels on alignment.
        edge = np.diff(estimate)
        edge_energy = np.dot(edge, edge)
        # Subtraction reduces energy when twice the dot product exceeds
        # the reference energy. Require a small margin in either band.
        aligned = np.dot(estimate, mic) >= 0.51 * energy or (
            edge_energy > len(mic) * 4
            and np.dot(edge, np.diff(mic)) >= 0.51 * edge_energy
        )
        if energy < 64 * len(mic) or not aligned:
            return pcm
        self.filtered_frames += 1
        return (
            np.clip(np.rint(mic - estimate), -32768, 32767).astype(np.int16).tobytes()
        )

    def filter(self, pcm, adc_at):
        np = self._np
        mic = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if (
            self._matched_at is not None
            and not 0 <= adc_at - self._matched_at <= _HOLD_SECONDS
        ):
            self._reset()
        if not mic.size or np.max(np.abs(mic)) < 16:
            return pcm
        behind = round(self._rate * _MAX_DELAY_SECONDS)
        ahead = round(self._rate * _CLOCK_TOLERANCE_SECONDS)
        reference = self._reference.samples(
            np, adc_at - behind / self._rate, len(mic) + behind + ahead, self._rate
        )
        if reference is None or np.max(np.abs(reference)) < 16:
            self._reset()
            return pcm

        # Search every sample. Decimation can skip the only aligned copy
        # of a transient, especially at 44.1 kHz.
        scores = _correlations(np, reference, mic)
        delay = int(np.argmax(np.abs(scores)))
        score = abs(float(scores[delay]))
        if score < _CONFIDENT and self._stable >= 2:
            # When a user speaks, the strongest match can be an unrelated
            # syllable. Do not fit the user's voice as a new playback path.
            return self._during_overlap(mic, reference, pcm)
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
            consistent = (
                self._delay_samples is not None
                and abs(self._delay_samples - delay) <= 1
                and 0.7 <= gain / self._gain <= 1.3
            )
            if score >= _CONFIDENT:
                self._stable = self._stable + 1 if consistent else 1
            else:
                self._stable = 0
            self._matched_at = adc_at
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
        if score >= _CONFIDENT and self._reflection:
            residual = self._joint_fit(mic, reference, delay, gain, residual)
        return np.clip(np.rint(residual), -32768, 32767).astype(np.int16).tobytes()
