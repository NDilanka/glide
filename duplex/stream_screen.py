"""Local OCR and a disposable screen for the streaming voice room."""

import io
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .stream_types import Scene

_CAPTURE_PIXELS = 24_000_000
_CAPTURE_SIDE = 8192
_OCR_SIZE = (1920, 1440)
_PNG_BYTES = 16 * 1024 * 1024
_MAX_LABELS = 48
_MAX_LABEL_LENGTH = 96
_MIN_CONFIDENCE = 85


def _line_boxes(tsv, width, height):
    lines = {}
    for row in tsv.splitlines():
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5":
            continue
        line = lines.setdefault(tuple(fields[1:5]), [])
        word = " ".join(fields[11].split())
        try:
            x, y, w, h = map(int, fields[6:10])
            confidence = float(fields[10])
        except ValueError:
            x = y = w = h = 0
            confidence = -1
        usable = (
            bool(word)
            and 0 < x < x + w < width
            and 0 < y < y + h < height
            and _MIN_CONFIDENCE <= confidence <= 100
        )
        line.append((word, usable, x, y, x + w, y + h))

    candidates = []
    for line in lines.values():
        words, usable, left, top, right, bottom = zip(*line)
        label = " ".join(word for word in words if word)
        if (
            0 < len(label) <= _MAX_LABEL_LENGTH
            and label.isprintable()
            and any(char.isalnum() for char in label)
        ):
            candidates.append(
                (label, all(usable), (min(left), min(top), max(right), max(bottom)))
            )

    # Count repeats even when one occurrence has unreliable OCR or geometry.
    occurrences = Counter(label.casefold() for label, _, _ in candidates)
    boxes = {}
    ambiguous = {}
    for label, usable, box in candidates:
        key = label.casefold()
        if occurrences[key] > 1:
            if len(ambiguous) < _MAX_LABELS:
                ambiguous.setdefault(key, label)
        elif usable and len(boxes) < _MAX_LABELS:
            boxes[label] = box
    return boxes, tuple(ambiguous.values())


def read_scene(
    image: Image.Image, tessdata: Path, revision: int
) -> tuple[Scene, dict[str, tuple[int, int, int, int]]]:
    """Read unique, confidently recognized lines and return boxes in PNG pixels."""
    from tesserocr import OEM, PSM, PyTessBaseAPI

    if (
        not isinstance(image, Image.Image)
        or min(image.size) == 0
        or max(image.size) > _CAPTURE_SIDE
        or image.width * image.height > _CAPTURE_PIXELS
        or getattr(image, "is_animated", False)
    ):
        raise ValueError("Invalid screen image")
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
    else:
        rgb = image.convert("RGB")
    rgb.info.clear()
    buffer = io.BytesIO()
    rgb.save(buffer, format="PNG", compress_level=3)
    if buffer.tell() > _PNG_BYTES:
        raise ValueError("Screen PNG is too large")

    width, height = rgb.size
    rgb.thumbnail(_OCR_SIZE, Image.Resampling.LANCZOS)
    with PyTessBaseAPI(
        path=str(tessdata.resolve()), lang="eng", oem=OEM.LSTM_ONLY, psm=PSM.SPARSE_TEXT
    ) as engine:
        engine.SetImageBytes(rgb.tobytes(), rgb.width, rgb.height, 3, rgb.width * 3)
        boxes, ambiguous = _line_boxes(engine.GetTSVText(0), rgb.width, rgb.height)

    if rgb.size != (width, height):
        boxes = {
            label: (
                left * width // rgb.width,
                top * height // rgb.height,
                (right * width + rgb.width - 1) // rgb.width,
                (bottom * height + rgb.height - 1) // rgb.height,
            )
            for label, (left, top, right, bottom) in boxes.items()
        }
    return Scene(revision, buffer.getvalue(), tuple(boxes), ambiguous), boxes


def test_card(*, alternate: bool = False) -> Image.Image:
    """Draw a mock desktop for the local voice demo."""
    image = Image.new("RGB", (1024, 640), "#dbe4ff")
    draw = ImageDraw.Draw(image)
    draw.ellipse((-240, -404, 928, 378), fill="#e8edff")
    draw.ellipse((415, 302, 1352, 1170), fill="#cad6fa")
    draw.rounded_rectangle((57, 65, 975, 587), 28, fill="#b9c6eb")
    draw.rounded_rectangle((50, 54, 968, 574), 28, fill="#ffffff")
    draw.rounded_rectangle((51, 55, 967, 125), 27, fill="#f4f6fc")
    draw.rectangle((51, 94, 967, 124), fill="#f4f6fc")
    draw.line((51, 124, 967, 124), fill="#e0e5f1", width=2)
    for x, color in ((78, "#f3a9b1"), (101, "#f0c89a"), (124, "#a6d2c1")):
        draw.ellipse((x, 83, x + 11, 94), fill=color)
    draw.rounded_rectangle((804, 82, 935, 96), 7, fill="#e2e8f5")

    font = ImageFont.load_default(size=36)
    first, second = ("Toolbar", "Menu") if alternate else ("Menu", "Toolbar")
    for x, label in ((87, first), (536, second)):
        draw.rounded_rectangle((x, 147, x + 392, 219), 17, fill="#eff3fd")
        draw.text((x + 24, 183), label, anchor="lm", font=font, fill="#202c52")

    calendar = "Photos" if alternate else "Calendar"
    tiles = (
        (87, 240, calendar, "#e7e5fd", "#aa9be3"),
        (536, 240, "Settings", "#def3ed", "#83c1ad"),
        (87, 397, "Downloads", "#faeddd", "#e3b375"),
        (536, 397, "Messages", "#e2effc", "#9abbdf"),
    )
    for x, y, label, background, accent in tiles:
        draw.rounded_rectangle((x, y, x + 392, y + 135), 18, fill=background)
        draw.rounded_rectangle((x + 24, y + 20, x + 50, y + 26), 3, fill=accent)
        draw.text((x + 24, y + 83), label, anchor="lm", font=font, fill="#202c52")
    return image
