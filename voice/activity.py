"""Detect the onset of voiced speech in 50 ms blocks of echo-filtered mono PCM."""

from collections import deque


class SpeechActivity:
    """Look for a changing voiced sound across three successive capture blocks."""

    def __init__(self):
        import numpy as np

        self._np = np
        self._format = None
        self._spectra = deque(maxlen=3)
        self.reset()

    def reset(self):
        self._spectra.clear()
        self._latched = False
        self._quiet_blocks = 0
        self.onset_ms = 0

    def feed(self, data, rate, *, raw=None):
        """Return True once per onset. Optional raw PCM is the pre-filter microphone."""
        np = self._np
        x = np.frombuffer(data, dtype="<i2").astype(np.float32)
        if rate <= 0 or len(x) < rate * 0.04 or len(x) > rate * 0.06:
            self.reset()
            return False
        if self._format != (rate, len(x)):
            self.reset()
            self._format = rate, len(x)
            self._window = np.hanning(len(x)).astype(np.float32)
            # Adjacent broad bands track vowel coloration independent of pitch.
            self._edges = (
                np.ceil(
                    np.array([100, 250, 500, 800, 1200, 1800, 2600, 4000])
                    * len(x)
                    / rate
                )
                .astype(int)
                .clip(0, len(x) // 2 + 1)
            )

        x -= x.mean()
        power = float(x @ x)
        voiced = power >= 180**2 * len(x)
        if voiced and raw is not None:
            original = np.frombuffer(raw, dtype="<i2").astype(np.float32)
            original -= original.mean()
            # A faint residual after substantial echo removal often carries the
            # speaker's own pitch and changing formants.
            voiced = power >= 0.10 * float(original @ original)
        if voiced:
            spectrum = abs(np.fft.rfft(x * self._window)) ** 2
            cumulative = np.concatenate(([0.0], np.cumsum(spectrum, dtype=float)))
            bands = np.diff(cumulative[self._edges])
            energy = bands.sum()
            # Autocorrelation within the normal voiced pitch range separates
            # sustained voicing from broadband noise and isolated impacts.
            correlation = np.fft.irfft(spectrum, n=len(x))
            periodicity = correlation[max(1, rate // 450) : rate // 65 + 1].max()
            voiced = (
                energy >= 0.45 * cumulative[-1] and periodicity >= 0.38 * correlation[0]
            )
        if not voiced:
            self._spectra.clear()
            self._quiet_blocks += 1
            if self._quiet_blocks >= 4:
                self._latched = False
            return False

        self._quiet_blocks = 0
        self._spectra.append(bands / energy)
        if self._latched or len(self._spectra) < 3:
            return False
        first, middle, last = self._spectra
        # Steady notes, chords and machine hum retain a fixed spectral shape.
        if min(abs(first - middle).sum(), abs(middle - last).sum()) < 0.065:
            return False
        self._latched = True
        self.onset_ms = round(1000 * len(x) * len(self._spectra) / rate)
        return True
