"""Independent local transcription of a short completed question candidate."""

import hashlib
import re
from pathlib import Path
from threading import Lock

# Validate the int8 files before handing paths to the native model loader.
_FILES = {
    "encoder-epoch-99-avg-1.int8.onnx": "52a48f46c17b19a36fe3927c4d59479bb16eeb2493313ed82c4bf775c2cb8bc8",
    "decoder-epoch-99-avg-1.int8.onnx": "783cd6b23b8db8e14a43804ecf972ae96e71499cce799e334ab95c961800d797",
    "joiner-epoch-99-avg-1.int8.onnx": "48de5d6467a2ab1e72cb5c4d828330be06524d877bc458118b6a4198ca031357",
    "tokens.txt": "49e3c2646595fd907228b3c6787069658f67b17377c60aeb8619c4551b2316fb",
}


_WHISPER_SHA256 = "4baf70dd0d7c4247ba2b81fafd9c01005ac77c2f9ef064e00dcf195d0e2fdd2f"
_WHISPER_SMALL_SHA256 = (
    "bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30"
)


def _whisper_text(text):
    if any(mark in text for mark in "[](){}<>♪♫"):
        return ""
    return " ".join(
        re.findall(r"[^\W_]+(?:'[^\W_]+)*", text.casefold().replace("’", "'"))
    )


def _whisper_samples(samples, rate):
    import numpy as np

    if rate == 16000:
        return samples
    if rate > 16000:
        # Windowed-sinc low-pass removes frequencies above the new Nyquist limit.
        x = np.arange(-40, 41)
        kernel = np.sinc(2 * 7200 / rate * x) * np.hamming(len(x))
        samples = np.convolve(
            samples, (kernel / kernel.sum()).astype(np.float32), mode="same"
        )
    return np.interp(
        np.arange(0, len(samples), rate / 16000), np.arange(len(samples)), samples
    ).astype(np.float32)


PARAKEET_ID = "parakeet-tdt-0.6b-v2-int8"


def is_parakeet_directory(path):
    """Identify the distinctive layout; Parakeet verifies every asset at load."""
    if path is None:
        return False
    root = Path(path).expanduser()
    if not root.is_dir() or not any(
        (root / f"{name}.int8.onnx").is_file()
        for name in ("encoder", "decoder", "joiner")
    ):
        return False
    if any((root / name).is_file() for name in _FILES if name.endswith(".onnx")):
        raise ValueError("Choose a directory containing only one question model.")
    return True


class ParakeetDraftVerifier:
    """A direct-question reader with no automatic approval score or legacy call path."""

    model_id = PARAKEET_ID
    draft_only = True

    def __init__(self, path):
        from duplex.parakeet import Parakeet

        self._engine = Parakeet(Path(path).expanduser())
        self._lock = Lock()

    def transcribe(self, pcm, rate):
        import numpy as np

        if (
            type(pcm) is not bytes
            or type(rate) is not int
            or not 8000 <= rate <= 192000
            or len(pcm) % 2
            or not rate // 2 <= len(pcm) <= 8 * rate
        ):
            return "", None
        if not self._lock.acquire(blocking=False):
            return "", None
        try:
            # Match the frozen rate adapter evaluated at 16 and 44.1 kHz.
            if rate != 24000:
                audio = np.frombuffer(pcm, dtype="<i2")
                times = np.arange(round(len(audio) * 24000 / rate)) * rate / 24000
                pcm = (
                    np.rint(np.interp(times, np.arange(len(audio)), audio))
                    .astype("<i2")
                    .tobytes()
                )
            return _whisper_text(self._engine.transcribe(pcm)), None
        finally:
            self._lock.release()


def direct_question_verifier(path):
    if is_parakeet_directory(path):
        return ParakeetDraftVerifier(path)
    return QuestionVerifier(path)


class QuestionVerifier:
    """Load a local Whisper file or Zipformer directory once for short endpoints."""

    def __init__(self, model_directory):
        root = Path(model_directory).expanduser()
        self._whisper = None
        self.model_id = "other"
        if root.is_file():
            with root.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
                if digest not in {
                    _WHISPER_SHA256,
                    _WHISPER_SMALL_SHA256,
                }:
                    raise ValueError(
                        f"Unexpected Whisper question model file: {root.name}"
                    )
            from pywhispercpp.model import Model

            self._whisper = Model(
                str(root.resolve()),
                n_threads=2,
                context_params={"use_gpu": False},
                language="en",
                no_context=True,
                no_timestamps=True,
                initial_prompt="",
                max_tokens=26,
                greedy={"best_of": 1},
                temperature_inc=0.0,
                single_segment=True,
                print_progress=False,
                print_timestamps=False,
                print_realtime=False,
                audio_ctx=384,
            )
            self.model_id = "small.en" if digest == _WHISPER_SMALL_SHA256 else "base.en"
            self._lock = Lock()
            return

        if not root.is_dir():
            raise FileNotFoundError(f"Question model path does not exist: {root}")
        if is_parakeet_directory(root):
            raise ValueError("Parakeet question drafts require --direct-questions.")
        import sherpa_onnx

        paths = {}
        for name, digest in _FILES.items():
            path = root / name
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError(
                        f"Unexpected Zipformer question model file: {name}"
                    )
            paths[path.stem.split("-")[0]] = str(path)

        self._engine = sherpa_onnx.OfflineRecognizer.from_transducer(
            **paths, provider="cpu", num_threads=1, decoding_method="greedy_search"
        )

    def __call__(self, pcm, rate):
        return self.transcribe(pcm, rate, scored=False)[0]

    def transcribe(self, pcm, rate, *, scored=True):
        """Return normalized words and an optional model score from the same call."""
        import numpy as np

        if (
            not isinstance(rate, int)
            or not 8000 <= rate <= 192000
            or len(pcm) % 2
            or not rate // 2 <= len(pcm) <= 8 * rate
        ):
            return "", None
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if self._whisper is not None:
            # Retired and current capture workers may briefly overlap. Whisper
            # has one mutable native context, so a busy verifier abstains.
            if not self._lock.acquire(blocking=False):
                return "", None
            try:
                segments = self._whisper.transcribe(
                    _whisper_samples(samples, rate), extract_probability=scored
                )
                words = _whisper_text(" ".join(segment.text for segment in segments))
                score = (
                    segments[0].probability if scored and len(segments) == 1 else None
                )
                return words, score
            finally:
                self._lock.release()
        stream = self._engine.create_stream()
        stream.accept_waveform(rate, samples)
        self._engine.decode_stream(stream)
        return " ".join(stream.result.text.lower().split()), None
