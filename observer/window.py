"""Find specified text in a user-shared window. No input dispatch or web server."""

import argparse
import asyncio
import base64
import io
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright
from tesserocr import OEM, PSM, PyTessBaseAPI

PAGE = Path(__file__).with_name("window.html").resolve().as_uri()
LIMIT = (1440, 900)


def tokens(text):
    return re.findall(r"\w+", text.casefold())


def locate(tsv, query, width, height):
    """Match adjacent whole words on one line. Mark ambiguity, never guess."""
    wanted = tokens(query)
    if not wanted:
        return []
    lines = {}
    for row in tsv.splitlines()[1:]:
        fields = row.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5":
            continue
        try:
            x, y, w, h = map(int, fields[6:10])
            confidence = float(fields[10])
        except ValueError:
            x = y = w = h = 0
            confidence = -1
        usable = (
            0 <= x < x + w <= width and 0 <= y < y + h <= height and confidence >= 70
        )
        words = tokens(fields[-1]) if usable else [None]
        line = lines.setdefault(tuple(fields[1:5]), [])
        line.extend((word, x, y, x + w, y + h) for word in words)
    matches = []
    for line in lines.values():
        for i in range(len(line) - len(wanted) + 1):
            group = line[i : i + len(wanted)]
            if [g[0] for g in group] != wanted:
                continue
            box = [
                min(g[1] for g in group),
                min(g[2] for g in group),
                max(g[3] for g in group),
                max(g[4] for g in group),
            ]
            if box not in matches:
                matches.append(box)
                if len(matches) >= 2:
                    return matches
    return matches


class Reader:
    def __init__(self, tessdata):
        self.engine = PyTessBaseAPI(
            path=str(tessdata.resolve()),
            lang="eng",
            oem=OEM.LSTM_ONLY,
            psm=PSM.SPARSE_TEXT,
        )

    def recognize(self, img):
        # Preserve all three color channels. Grayscale can merge differently
        # colored words into their background and hide an ambiguous second hit.
        rgb = img if img.mode == "RGB" else img.convert("RGB")
        pixels = rgb.tobytes()
        self.engine.SetImageBytes(pixels, rgb.width, rgb.height, 3, rgb.width * 3)
        return self.engine.GetTSVText(0)

    def find(self, encoded, query):
        if (
            not isinstance(encoded, str)
            or len(encoded) > 8_000_000
            or not isinstance(query, str)
            or not 1 <= len(query) <= 96
        ):
            raise ValueError("Invalid frame or query")
        data = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(data), formats=("PNG",)) as img:
            if (
                not (3 <= img.width <= LIMIT[0] and 3 <= img.height <= LIMIT[1])
                or img.is_animated
            ):
                raise ValueError("Unexpected image geometry")
            try:
                return locate(self.recognize(img), query, img.width, img.height)
            finally:
                self.engine.Clear()
                self.engine.ClearAdaptiveClassifier()


async def open_reader(browser, tessdata):
    context = await browser.new_context(
        offline=True,
        service_workers="block",
        accept_downloads=False,
        viewport=None,
        no_viewport=True,
    )
    pool = ThreadPoolExecutor(max_workers=1)
    loop = asyncio.get_running_loop()
    reader = None
    closed = False

    async def close():
        nonlocal closed
        if closed:
            return
        closed = True
        try:
            await context.close()
        finally:
            try:
                if reader is not None:
                    await loop.run_in_executor(pool, reader.engine.End)
            finally:
                pool.shutdown(wait=False)

    try:
        await context.route(
            "**/*",
            lambda route: (
                route.continue_() if route.request.url == PAGE else route.abort()
            ),
        )
        page = await context.new_page()
        reader = await loop.run_in_executor(pool, Reader, tessdata)
        lock = asyncio.Lock()

        async def find(source, encoded, query):
            if (
                source["page"] != page
                or source["frame"] != page.main_frame
                or page.url != PAGE
                or lock.locked()
            ):
                raise ValueError(
                    "Only one frame from the local reader may be processed at a time"
                )
            async with lock:
                return await loop.run_in_executor(pool, reader.find, encoded, query)

        await page.expose_binding("findLocal", find)
        await page.goto(PAGE)
    except BaseException:
        await close()
        raise

    return page, close


async def run(args):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=False,
            channel="msedge" if args.edge else None,
            args=["--disable-gpu"],
        )
        try:
            page, close = await open_reader(browser, args.tessdata)
            try:
                if not page.is_closed():
                    await page.wait_for_event("close", timeout=0)
            finally:
                await close()
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--tessdata", type=Path, required=True)
    asyncio.run(run(parser.parse_args()))
