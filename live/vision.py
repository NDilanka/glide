"""Optional, local OCR verification for visible control labels."""

import io
import math
import threading
from pathlib import Path

from PIL import Image

_MAX_SIZE = 4096
_MAX_PNG_BYTES = 16 * 1024 * 1024
_MAX_CROP_PIXELS = 1_000_000
_MIN_CONFIDENCE = 85


def _normalize(text):
    return " ".join(text.casefold().split())


def _dominant_text(tsv, width, height):
    words = []
    for row in tsv.splitlines()[1:]:
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5":
            continue
        x, y, w, h = map(int, fields[6:10])
        confidence = float(fields[10])
        word = fields[11].strip()
        if (
            0 < x < x + w < width
            and 0 < y < y + h < height
            and confidence >= 45
            and any(char.isalnum() for char in word)
        ):
            words.append((x, y, w, h, confidence, word))
    anchor = max(
        (word for word in words if word[4] >= _MIN_CONFIDENCE and len(word[5]) >= 2),
        key=lambda word: (word[3], word[4]),
        default=None,
    )
    if anchor is None:
        return ""
    # Control titles can share a crop with smaller captions or status data.
    # Compare the whole dominant line so a prefix cannot verify a longer label.
    _, top, _, tallest, _, _ = anchor
    center = top + tallest / 2
    line = []
    for x, y, _, h, score, word in words:
        if abs(y + h / 2 - center) <= tallest * 0.38:
            if h >= tallest * 0.60:
                if score < _MIN_CONFIDENCE:
                    return ""
                line.append((x, word))
        elif h >= tallest * 0.82 and score >= _MIN_CONFIDENCE and len(word) >= 2:
            return ""
    return _normalize(" ".join(word for _, word in sorted(line)))


class Vision:
    """Check control label text against a fresh PNG at matching CSS-pixel scale."""

    def __init__(self, tessdata_path):
        from tesserocr import OEM, PSM, PyTessBaseAPI

        self._lock = threading.Lock()
        self._engine = PyTessBaseAPI(
            path=str(Path(tessdata_path).resolve()),
            lang="eng",
            oem=OEM.LSTM_ONLY,
            psm=PSM.SPARSE_TEXT,
        )

    def verify(self, png_bytes, control):
        if (
            not isinstance(png_bytes, bytes)
            or not 0 < len(png_bytes) <= _MAX_PNG_BYTES
            or not isinstance(control, dict)
            or control.get("kind") not in ("click", "fill", "select")
        ):
            return False
        label, box = control.get("label"), control.get("box")
        if (
            not isinstance(label, str)
            or not 1 <= len(label) <= 64
            or not label.isprintable()
            or not label.strip()
            or not isinstance(box, (list, tuple))
            or len(box) != 4
            or not all(
                type(value) in (int, float) and 0 <= value <= _MAX_SIZE for value in box
            )
        ):
            return False
        x, y, w, h = box
        left, top = math.ceil(x), math.ceil(y)
        right, bottom = math.floor(x + w), math.floor(y + h)
        width, height = right - left, bottom - top
        if min(width, height) < 8 or width * height > _MAX_CROP_PIXELS:
            return False
        try:
            with Image.open(io.BytesIO(png_bytes), formats=("PNG",)) as image:
                if not (
                    right <= image.width <= _MAX_SIZE
                    and bottom <= image.height <= _MAX_SIZE
                ) or getattr(image, "is_animated", False):
                    return False
                crop = image.crop((left, top, right, bottom))
                if "A" in crop.getbands() or "transparency" in crop.info:
                    crop = Image.alpha_composite(
                        Image.new("RGBA", crop.size, "white"), crop.convert("RGBA")
                    )
                crop = crop.convert("L")
                crop = crop.resize(
                    (crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS
                )
            with self._lock:
                if self._engine is None:
                    return False
                try:
                    self._engine.SetImageBytes(
                        crop.tobytes(), crop.width, crop.height, 1, crop.width
                    )
                    tsv = self._engine.GetTSVText(0)
                finally:
                    self._engine.Clear()
            return _dominant_text(tsv, crop.width, crop.height) == _normalize(label)
        except (Image.DecompressionBombError, OSError, RuntimeError, ValueError):
            return False

    def close(self):
        with self._lock:
            if self._engine is not None:
                self._engine.End()
                self._engine = None
