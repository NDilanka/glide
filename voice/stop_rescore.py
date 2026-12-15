"""Check a borderline interruption again after estimating the local noise spectrum."""

import json


class StopRescorer:
    """Keep one bounded utterance in RAM. A capture boundary replaces the instance."""

    def __init__(self, model, rate, grammar):
        self.model = model
        self.rate = rate
        self.grammar = grammar
        self.clear()

    def clear(self):
        self.blocks = bytearray()
        self.leading = True
        self.overflow = False

    def feed(self, block, level):
        if self.overflow:
            return
        self.blocks.extend(block)
        if self.leading and level <= -48:
            # Keep up to half a second to estimate the background.
            del self.blocks[: max(0, len(self.blocks) - self.rate)]
            return
        self.leading = False
        if len(self.blocks) > self.rate * 2 * 4:
            self.blocks.clear()
            self.overflow = True

    def open_confirms(self, phrase):
        """Check the complete short segment against an unrestricted vocabulary."""
        if self.overflow or not self.blocks:
            return False
        import numpy as np
        from vosk import KaldiRecognizer

        audio = np.frombuffer(self.blocks, dtype="<i2").astype(float)
        gain = min(32, 8000 / max(1, np.quantile(abs(audio), 0.99)))
        decoder = KaldiRecognizer(self.model, self.rate)
        decoder.SetWords(True)
        decoder.AcceptWaveform(
            np.clip(audio * gain, -32768, 32767).astype("<i2").tobytes()
        )
        words = json.loads(decoder.FinalResult()).get("result", [])
        return [entry["word"] for entry in words] == phrase.split() and all(
            entry["conf"] >= 0.90 for entry in words
        )

    def confirms(self, phrase):
        if self.overflow or not self.blocks:
            return False
        try:
            import numpy as np
        except ModuleNotFoundError:
            return False
        from vosk import KaldiRecognizer

        audio = np.frombuffer(self.blocks, dtype="<i2").astype(float)
        window_size = max(4, round(self.rate * 0.025))
        hop = window_size // 2
        window = np.sqrt(np.hanning(window_size))
        padded = np.pad(audio, (hop, window_size))
        frames = np.lib.stride_tricks.sliding_window_view(padded, window_size)[::hop]
        spectrum = np.fft.rfft(frames * window)
        power = abs(spectrum) ** 2
        floor = np.quantile(power, 0.25, axis=0)
        mask = np.maximum(0.06, 1 - 1.6 * floor / (power + 1))
        cleaned = np.fft.irfft(spectrum * mask, n=window_size) * window
        output = np.zeros(len(padded))
        for index, frame in enumerate(cleaned):
            start = index * hop
            output[start : start + window_size] += frame
        output = output[hop : hop + len(audio)]
        output *= min(32, 8000 / max(1, np.quantile(abs(output), 0.99)))
        decoder = KaldiRecognizer(self.model, self.rate, json.dumps(self.grammar))
        decoder.SetWords(True)
        decoder.AcceptWaveform(np.clip(output, -32768, 32767).astype("<i2").tobytes())
        result = json.loads(decoder.FinalResult())
        words = result.get("result", [])
        return (
            result.get("text") == phrase
            and [entry["word"] for entry in words] == phrase.split()
            and all(entry["conf"] >= 0.90 for entry in words)
        )
