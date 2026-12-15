"""A second, unrestricted local decoding of a short question endpoint."""

import json


def slower_reading(model, rate, audio):
    """Replay the same endpoint 5% slower, retaining the entire utterance."""
    import numpy as np
    from vosk import KaldiRecognizer

    samples = np.frombuffer(audio, dtype="<i2")
    slowed = np.interp(
        np.arange(0, len(samples), 0.95), np.arange(len(samples)), samples
    )
    pcm = slowed.astype("<i2").tobytes()
    decoder = KaldiRecognizer(model, rate)
    decoder.SetWords(True)
    chunk = 2 * (rate // 20)
    for start in range(0, len(pcm), chunk):
        decoder.AcceptWaveform(pcm[start : start + chunk])
    return json.loads(decoder.FinalResult())
