"""Conservative two-transient Stop detector for a local, armed microphone stream."""

import math
from collections import deque
from dataclasses import dataclass


@dataclass
class _Impact:
    start: int
    eligible: bool
    peak: float = 0.0
    broadband: bool = False


class ClapPair:
    """Track 10 ms windows in sample time; retain only a partial PCM window."""

    def __init__(self, rate):
        import numpy as np

        self.np = np
        self.size = max(1, round(rate * 0.010))
        self.window = np.hanning(self.size)
        self.high = np.fft.rfftfreq(self.size, 1 / rate) >= 1600
        self.rate = rate
        self.reset()

    def reset(self):
        self.buf = b""
        self.tick = 0
        self.ambient = deque(maxlen=32)
        self.last_level = 0
        self.quiet = 0
        self.burst = None
        self.first = None
        self.confirm = False
        self.end_at = None

    def accept(self, pcm, at=None):
        if at is not None:
            if self.end_at is not None and abs(at - self.end_at) > 0.025:
                self.reset()
            self.end_at = at + len(pcm) / (2 * self.rate)
        data = self.buf + pcm
        width = self.size * 2
        limit = len(data) - len(data) % width
        self.buf = data[limit:]
        detected = False
        for pos in range(0, limit, width):
            block = self.np.frombuffer(
                data, dtype="<i2", count=self.size, offset=pos
            ).astype(float)
            if self._block(block):
                detected = True
        return detected

    def _block(self, block):
        np = self.np
        self.tick += 1
        level = math.sqrt(float(block @ block) / len(block))
        previous, self.last_level = self.last_level, level
        if len(self.ambient) < 10:
            self.ambient.append(level)
            return False
        floor = max(5.0, sorted(self.ambient)[len(self.ambient) // 2])
        # Quiet history is relative to the local background; the absolute floor
        # avoids treating quantization noise as a transient on silent devices.
        quiet = level < max(65.0, floor * (1.8 if self.burst is not None else 3))
        if quiet:
            self.ambient.append(level)
            if self.burst is not None:
                self._finish()
            self.quiet += 1
            if self.confirm and self.quiet >= 11:
                self.confirm = False
                self.first = None
                return True
            return False

        if self.burst is None:
            if self.confirm:
                # More transients during the confirming silence invalidate the pair.
                self.confirm = False
                self.first = None
            abrupt = level >= max(140.0, 6 * floor, 2.7 * previous)
            self.burst = _Impact(self.tick, self.quiet >= 8 and abrupt)
        self.quiet = 0
        burst = self.burst
        if level >= burst.peak:
            burst.peak = level
            if burst.eligible and self.tick - burst.start < 7:
                spectrum = abs(np.fft.rfft((block - block.mean()) * self.window)) ** 2
                energy = max(1.0, spectrum.sum())
                burst.broadband = bool(
                    spectrum[self.high].sum() / energy >= 0.28
                    and spectrum.max() / energy < 0.22
                    and abs(block).max() / max(1.0, level) < 7
                    and np.mean(abs(block) >= 32760) < 0.06
                )
        return False

    def _finish(self):
        burst = self.burst
        self.burst = None
        if (
            not burst.eligible
            or not burst.broadband
            or not 2 <= self.tick - burst.start <= 7
        ):
            self.first = None
            return
        if self.first is not None:
            previous, previous_peak = self.first
            if (
                18 <= burst.start - previous <= 55
                and 0.25 <= burst.peak / previous_peak <= 4
            ):
                self.confirm = True
        self.first = (burst.start, burst.peak)
