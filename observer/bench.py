"""Compare local OCR on generated windows. Times exclude rendering and PNG encoding."""

import argparse
import base64
import hashlib
import io
import json
import os
import platform
import statistics
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from tesserocr import tesseract_version

from .window import Reader


class Original(Reader):
    def recognize(self, img):
        self.engine.SetImage(img.convert("RGB"))
        return self.engine.GetTSVText(0)


class Grayscale(Reader):
    def recognize(self, img):
        gray = img.convert("L")
        pixels = gray.tobytes()
        self.engine.SetImageBytes(pixels, gray.width, gray.height, 1, gray.width)
        return self.engine.GetTSVText(0)


def font_file():
    paths = [Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
             Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf",
             Path("/System/Library/Fonts/Supplemental/Arial.ttf")]
    return next(path for path in paths if path.is_file())


def png(image):
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def scenes(font):
    fonts = {n: ImageFont.truetype(str(font), n) for n in [15, 18, 28, 42]}
    def window():
        img = Image.new("RGBA", (1440, 900), "#ffffff")
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, 1440, 68), fill="#edf2f5")
        d.text((40, 12), "Document workspace", font=fonts[28], fill="#182e3d")
        d.text((80, 140), "Weekly review", font=fonts[42], fill="#132d39")
        return img
    def label(image, pos, phrase, size=18):
        draw = ImageDraw.Draw(image)
        draw.text(pos, phrase, font=fonts[size], fill="#253a44")
        return draw.textbbox(pos, phrase, font=fonts[size])

    img = window()
    phrase = "Weekly review"
    heading = ImageDraw.Draw(img).textbbox((80, 140), phrase, font=fonts[42])
    yield "heading", img, phrase, [heading]
    label_box = label(img, (940, 672), "Save draft", 15)
    for row in range(8):
        label(img, (95, 250 + row*53), f"Project notes   Meeting {row+1}", 18)
        label(img, (550, 250 + row*53), "Ready for review", 18)
    yield "small_clutter", img, "Save draft", [label_box]
    second = label(img, (400, 780), "Save draft", 15)
    yield "duplicate", img, "Save draft", [label_box, second]
    yield "absent", img, "Send document", []
    yield "selected_crop", img.crop((865, 605, 1225, 795)), "Save draft", [
        (label_box[0]-865, label_box[1]-605, label_box[2]-865, label_box[3]-605)]

    # These colors have near-identical grayscale luminance. Losing the second
    # occurrence converts a correctly ambiguous result into a false unique hit.
    color = Image.new("RGBA", (1440, 900), "#ff0000")
    draw = ImageDraw.Draw(color)
    phrase = "Review notes"
    positions = [(40, 180), (520, 540)]
    for point, ink in zip(positions, ["white", "#008200"]):
        draw.text(point, phrase, font=fonts[28], fill=ink)
    yield "color_duplicate", color, phrase, [draw.textbbox(p, phrase, font=fonts[28]) for p in positions]


def correct(matches, boxes):
    if len(matches) != len(boxes):
        return False
    return all(any(abs(a[0]-b[0]) <= 6 and abs(a[2]-b[2]) <= 6
                   and abs(a[1]-b[1]) <= 6 and abs(a[3]-b[3]) <= 6
                   for a in matches) for b in boxes)


def benchmark(data, repeats, font):
    readers = {}
    try:
        for key, impl in (("original_rgb", Original), ("production", Reader), ("gray_trial", Grayscale)):
            readers[key] = impl(data)
        rows = []
        for name, img, query, boxes in scenes(font):
            encoded = png(img)
            # Rotate execution order to distribute cold buffers and machine load.
            timings = {key: [] for key in readers}
            outputs = {}
            for trial in range(repeats):
                keys = list(readers)
                for key in keys[trial % len(keys):] + keys[:trial % len(keys)]:
                    start = time.perf_counter()
                    found = readers[key].find(encoded, query)
                    timings[key].append(round(1000*(time.perf_counter()-start), 2))
                    if key in outputs and outputs[key] != found:
                        raise RuntimeError(f"Unstable OCR for {name} using {key}")
                    outputs[key] = found
            rows.append({"case": name, "size": img.size, "expected_matches": len(boxes),
                         "observed_matches": {key: len(m) for key, m in outputs.items()},
                         "correct": {key: correct(m, boxes) for key, m in outputs.items()},
                         "exact_baseline_boxes": {key: m == outputs["original_rgb"] for key, m in outputs.items()},
                         "median_ms": {key: statistics.median(v) for key, v in timings.items()},
                         "samples_ms": timings})
        return {"platform": platform.system(), "font": font.name, "repeats": repeats,
                "engine": tesseract_version().splitlines()[0],
                "eng_traineddata_sha256": hashlib.sha256((data/"eng.traineddata").read_bytes()).hexdigest(),
                "cases": rows,
                "passed": all(r["correct"]["production"] and r["correct"]["original_rgb"]
                              and r["exact_baseline_boxes"]["production"] for r in rows)}
    finally:
        for reader in readers.values():
            reader.engine.End()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3, choices=range(1, 16))
    parser.add_argument("--font", type=Path)
    args = parser.parse_args()
    result = benchmark(args.tessdata, args.repeats, args.font or font_file())
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
