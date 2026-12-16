"""Optional offline English transcription using Parakeet-TDT 0.6B v2 INT8."""

import hashlib
from pathlib import Path
from threading import Lock

# csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8, CC BY 4.0,
# revision 84b478d541cdbf0c296a7ab5f1e20a6f8f998114.
_ASSETS = {
    "tokens.txt": "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d",
    "decoder.int8.onnx": "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41",
    "joiner.int8.onnx": "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428",
    "encoder.int8.onnx": "92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b",
}
_INPUT_RATE = 24000
_MODEL_RATE = 16000


class Parakeet:
    """Transcribe one complete 24 kHz mono signed PCM16 utterance at a time."""

    def __init__(self, path: Path):
        paths = {}
        for name, expected in _ASSETS.items():
            asset = Path(path) / name
            try:
                if not asset.is_file():
                    raise FileNotFoundError
                with asset.open("rb") as source:
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
            except OSError:
                raise FileNotFoundError(
                    "Parakeet model assets are unavailable."
                ) from None
            if digest != expected:
                raise ValueError("Parakeet model asset verification failed.")
            paths[name.split(".")[0]] = str(asset)
        try:
            import sherpa_onnx
        except (ImportError, OSError):
            raise RuntimeError("The local Parakeet runtime is unavailable.") from None
        try:
            self._engine = sherpa_onnx.OfflineRecognizer.from_transducer(
                **paths,
                num_threads=2,
                provider="cpu",
                model_type="nemo_transducer",
                debug=False,
            )
        except Exception:  # noqa: BLE001 - native errors may include private context
            raise RuntimeError(
                "Could not initialize the local Parakeet model."
            ) from None
        self._lock = Lock()

    def transcribe(self, pcm: bytes) -> str:
        """Return the decoded text, or an empty string for an unrecognized utterance."""
        if type(pcm) is not bytes:
            raise TypeError("Parakeet requires immutable PCM bytes.")
        if not pcm or len(pcm) % 2 or len(pcm) > 20 * _INPUT_RATE * 2:
            raise ValueError("Expected a nonempty PCM16 utterance up to 20 seconds.")
        # The native frontend needs at least half its 10 ms frame shift.
        if len(pcm) < 2 * (_INPUT_RATE // 200):
            raise ValueError("PCM is too short for a Parakeet feature frame.")
        # The model can decode a filler syllable from short digital silence.
        if not any(pcm):
            return ""
        try:
            import numpy as np

            with self._lock:
                audio = np.frombuffer(pcm, dtype="<i2")
                # Match the validation replay's linear interpolation at 24 -> 16 kHz.
                times = np.arange(round(len(audio) * _MODEL_RATE / _INPUT_RATE))
                samples = np.interp(
                    times * _INPUT_RATE / _MODEL_RATE, np.arange(len(audio)), audio
                )
                stream = self._engine.create_stream()
                stream.accept_waveform(_MODEL_RATE, samples.astype(np.float32) / 32768)
                self._engine.decode_stream(stream)
                text = stream.result.text
        except Exception:  # noqa: BLE001 - native errors may include private context
            raise RuntimeError("Local Parakeet transcription failed.") from None
        if not isinstance(text, str) or len(text) > 2048:
            raise RuntimeError("Invalid local Parakeet transcript.")
        return text.strip()
