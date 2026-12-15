"""Optional local corroboration of a completed interruption command."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

# The native loader can terminate the host process on invalid model inputs.
# Validate the four files from the pinned English GigaSpeech archive first.
_FILES = {
    "tokens": (
        "tokens.txt",
        "fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53",
    ),
    "encoder": (
        "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678",
    ),
    "decoder": (
        "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "e40ff43297abe815e8898494c17e71bba2152d9d40fa3eb803f75d0f7533329a",
    ),
    "joiner": (
        "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        "eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c",
    ),
}


class StopSpotter:
    """Load a user-supplied model once. Each recognition segment has its own stream."""

    def __init__(self, model_directory, *, codeword=False):
        import sherpa_onnx

        paths = {}
        for key, (name, digest) in _FILES.items():
            path = Path(model_directory).expanduser() / name
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError(
                        f"Unexpected GigaSpeech keyword model file: {name}"
                    )
            paths[key] = str(path)

        # Sherpa takes a filename at model initialization. Only the constant
        # keyword is written here. The model loads it before the directory closes.
        with TemporaryDirectory() as directory:
            keywords = Path(directory) / "keywords.txt"
            keywords.write_text(
                "▁G LI DE ▁ST O P @GLIDE_STOP\n▁G LI DE ▁CAN CE L @GLIDE_CANCEL\n"
                + ("▁RE D ▁PA ND A @RED_PANDA\n" if codeword else ""),
                encoding="utf-8",
            )
            self._engine = sherpa_onnx.KeywordSpotter(
                **paths,
                keywords_file=str(keywords),
                provider="cpu",
                num_threads=1,
                max_active_paths=8,
                keywords_score=1.5,
                keywords_threshold=0.15,
                num_trailing_blanks=2,
            )

    def stream(self, sample_rate):
        return _StopStream(self._engine, sample_rate)


class _StopStream:
    def __init__(self, engine, sample_rate):
        if not isinstance(sample_rate, int) or sample_rate <= 0:
            raise ValueError("Expected a positive integer input sample rate.")
        self._engine = engine
        self._rate = sample_rate
        self.reset()

    def reset(self):
        """Discard all previous features and hits at every recognition boundary."""
        self._stream = self._engine.create_stream()
        self.matched = False
        self.phrase = None
        self._finished = False

    def _decode(self):
        while not self.matched and self._engine.is_ready(self._stream):
            self._engine.decode_stream(self._stream)
            self.phrase = {
                "GLIDE_STOP": "glide stop",
                "GLIDE_CANCEL": "glide cancel",
                "RED_PANDA": "red panda",
            }.get(self._engine.get_result(self._stream))
            self.matched = self.phrase is not None

    def accept(self, data):
        """Consume a mono signed little-endian 16-bit PCM block on the capture worker."""
        if self._finished:
            raise RuntimeError("Reset the keyword stream before the next utterance.")
        if not self.matched and data:
            samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
            self._stream.accept_waveform(self._rate, samples)
            self._decode()

    def finish(self):
        """Resolve trailing model context for the primary recognizer's completed utterance."""
        if not self._finished and not self.matched:
            self._stream.accept_waveform(
                self._rate, np.zeros(int(0.66 * self._rate), np.float32)
            )
            self._stream.input_finished()
            self._decode()
        self._finished = True
        return self.matched
