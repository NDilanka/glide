"""Local visual grounding worker. The input pipe carries RGB and a word, never app state."""

import base64
import io
import json
import math
import os
import select
import subprocess
import sys

from PIL import Image


def unique_match(tsv, label, width, height):
    candidates = []
    for row in tsv.splitlines()[1:]:
        fields = row.split("\t", 11)
        if (
            len(fields) != 12
            or fields[0] != "5"
            or fields[-1].casefold() != label.casefold()
        ):
            continue
        x, y, w, h = map(int, fields[6:10])
        score = float(fields[10])
        if not (
            0 <= x < x + w <= width
            and 0 <= y < y + h <= height
            and math.isfinite(score)
        ):
            return None
        candidates.append((x, y, w, h, score))
    return candidates[0] if len(candidates) == 1 and candidates[0][-1] >= 85 else None


def transcribe(worker, crop, timeout=15):
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    # Do not send the requested label to the second model.
    request = {
        "image": base64.b64encode(buf.getvalue()).decode(),
        "instruction": "Transcribe",
    }
    worker.stdin.write(json.dumps(request).encode() + b"\n")
    worker.stdin.flush()
    if not select.select([worker.stdout], [], [], timeout)[0]:
        raise TimeoutError("VLM unavailable")
    reply = json.loads(worker.stdout.readline(4096))
    return reply["text"].strip()


def infer(header, rgb, worker, engine=None):
    w, h, label = (header[k] for k in ("width", "height", "instruction"))
    if engine is not None:
        engine.SetImageBytes(rgb, w, h, 3, w * 3)
        tsv = engine.GetTSVText(0)
        engine.Clear()
    else:
        ppm = f"P6\n{w} {h}\n255\n".encode() + rgb
        tsv = subprocess.run(
            [
                "tesseract",
                "stdin",
                "stdout",
                "-l",
                "eng",
                "--oem",
                "1",
                "--psm",
                "11",
                "tsv",
            ],
            input=ppm,
            capture_output=True,
            check=True,
            timeout=3,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        ).stdout.decode()
    match = unique_match(tsv, label, w, h)
    result = {"status": "abstain"}
    if not match:
        return result
    x, y, bw, bh, score = match
    result["confidence"] = score
    cx, cy = x + bw // 2, y + bh // 2
    if worker:
        image = Image.frombytes("RGB", (w, h), rgb)
        half_w, half_h = max(68, bw // 2 + 8), max(21, bh // 2 + 6)
        region = (
            max(0, cx - half_w),
            max(0, cy - half_h),
            min(w, cx + half_w),
            min(h, cy + half_h),
        )
        text = transcribe(worker, image.crop(region))
        result["transcription"] = text
        if text.casefold() != label.casefold():
            return result
    result.update(status="match", point=[cx, cy])
    return result


def main():
    worker = engine = None
    try:
        if "GLIDE_TESSDATA" in os.environ:
            os.environ["OMP_THREAD_LIMIT"] = "1"
            import tesserocr

            engine = tesserocr.PyTessBaseAPI(
                path=os.environ["GLIDE_TESSDATA"],
                lang="eng",
                oem=tesserocr.OEM.LSTM_ONLY,
                psm=tesserocr.PSM.SPARSE_TEXT,
            )
        if sys.argv[1:]:
            worker = subprocess.Popen(
                sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE
            )
            transcribe(worker, Image.new("RGB", (140, 44), "white"), timeout=120)
        print("ready", flush=True)
        while line := sys.stdin.buffer.readline(2048):
            header = json.loads(line)
            size = header["width"] * header["height"] * 3
            if not 0 < size <= 900 * 600 * 3:
                raise ValueError("invalid frame extent")
            rgb = sys.stdin.buffer.read(size)
            if len(rgb) != size:
                raise EOFError("incomplete frame")
            print(json.dumps(infer(header, rgb, worker, engine)), flush=True)
    finally:
        if engine is not None:
            engine.End()
        if worker:
            worker.stdin.close()
            try:
                worker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()


if __name__ == "__main__":
    main()
