"""Voice steering lab. Highlight a label on a disposable card or shared window."""

import argparse
import asyncio
import base64
import io
import json
import os
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from .steer_typed import typed
from .steering import Steering
from .stream_screen import read_scene, test_card

PAGE = "https://glide.invalid/steer"


def card_data():
    buf = io.BytesIO()
    test_card().save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def snapshot(raw):
    if raw == "":
        return test_card()
    if type(raw) is not str or len(raw) > 6_000_000:
        raise ValueError
    image = Image.open(
        io.BytesIO(base64.b64decode(raw, validate=True)), formats=["PNG"]
    )
    if max(image.size) > 1600 or image.height > 1000 or image.is_animated:
        raise ValueError
    return image


class Panel:
    """Bind a provider and the active OCR geometry to a single trusted page."""

    def __init__(self, stream, args):
        self.stream = stream
        self.args = args
        self.revision = 0
        self.generation = 0
        self.boxes = {}
        self.active = False

    def stop(self):
        self.generation += 1
        self.active = False
        self.boxes.clear()
        self.stream.stop()

    async def handle(self, op, revision, value=None):
        if type(revision) is not int or revision < self.revision:
            return False
        if op in ("typed", "follow") and revision > self.revision:
            self.revision = revision
            self.stop()
            if (
                not isinstance(value, dict)
                or type(value.get("text")) is not str
                or len(value["text"]) > 300
            ):
                return False
            raw = value["pixels"]
            if self.args.provider != "local" and raw != "":
                return False
            generation = self.generation
            scene, boxes = await asyncio.to_thread(
                lambda: read_scene(snapshot(raw), self.args.tessdata, revision)
            )
            if generation != self.generation or revision != self.revision:
                return False
            if op == "follow":
                text = value["text"]
                if text in boxes:
                    return ["point", text, boxes[text]]
                return ["abstain", "", None]
            last = value.get("last")
            kind, text = typed(
                value["text"],
                scene.labels + scene.ambiguous * 2,
                last if type(last) is str and last in boxes else None,
            )
            return [
                kind,
                text,
                boxes.get(text) if kind in ("point", "circle") else None,
            ]
        if op in ("start", "stop", "changed") and revision > self.revision:
            self.revision = revision
            self.stop()
            if op != "start":
                return True
            if not isinstance(value, dict) or value.get("consent") is not True:
                return False
            if self.args.provider != "local" and (
                value.get("pixels") != "" or value.get("provider") != self.args.provider
            ):
                return False
            generation = self.generation
            scene, boxes = await asyncio.to_thread(
                lambda: read_scene(
                    snapshot(value["pixels"]), self.args.tessdata, revision
                )
            )
            if generation != self.generation or revision != self.revision or not boxes:
                return False
            self.boxes = boxes
            self.stream.begin(scene, consent=True)
            self.active = True
            return True
        if revision != self.revision or not self.active:
            return False
        if op == "audio":
            if (
                type(value) is not list
                or len(value) != 2
                or type(value[1]) is not str
                or len(value[1]) != 3200
            ):
                raise ValueError
            return self.stream.send(
                revision, value[0], base64.b64decode(value[1], validate=True)
            )
        if op == "poll":
            return [
                [
                    e.kind,
                    e.text,
                    self.boxes.get(e.text)
                    if e.kind in ("preview", "suggest", "final")
                    else None,
                ]
                for e in self.stream.poll()
                if e.revision == revision
            ]
        raise ValueError


async def run(browser, args, factory):
    ctx = await browser.new_context(
        offline=True, accept_downloads=False, service_workers="block"
    )

    async def route(r):
        if r.request.url == PAGE and r.request.is_navigation_request():
            html = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
            js = Path(__file__).with_name("steer_cursor.js").read_text(encoding="utf8")
            await r.fulfill(
                body=html.replace("/* cursor module */", js),
                content_type="text/html; charset=utf-8",
            )
        else:
            await r.abort()

    await ctx.route("**/*", route)
    page = await ctx.new_page()
    await page.goto(PAGE)
    if page.url != PAGE:
        raise RuntimeError("Cannot open steering lab")
    stream = Steering(factory)
    panel = Panel(stream, args)
    closed = asyncio.Event()

    def finish(*_):
        panel.stop()
        stream.close()
        closed.set()

    async def bridge(source, op, rev, value=None):
        if (
            source["page"] != page
            or source["frame"] != page.main_frame
            or page.url != PAGE
            or closed.is_set()
        ):
            return False
        try:
            return await panel.handle(op, rev, value)
        except Exception:
            if args.verify:
                raise
            if rev == panel.revision:
                panel.stop()
            return False

    page.on("close", finish)
    page.on("crash", finish)
    browser.on("disconnected", finish)
    try:
        await page.expose_binding("bridge", bridge)
        await page.evaluate(
            "([kind, image]) => setup(kind, image)", [args.provider, card_data()]
        )
        if args.question_model:
            await page.locator("#kind").evaluate(
                "(e)=>e.textContent='Offline · Vosk + Whisper + OCR'"
            )
        if args.attended:
            from .check_steer_attended import check

            print(json.dumps(await check(page, synthetic=args.verify), indent=2))
        elif args.verify:
            from .check_steer_panel import verify

            print(json.dumps(await verify(page), indent=2))
        else:
            await closed.wait()
    finally:
        finish()
        await ctx.close()
        await asyncio.to_thread(stream.wait_closed)


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tessdata", type=Path, required=True)
    p.add_argument("--model", type=Path, help="Offline Vosk speech model directory")
    p.add_argument(
        "--provider", choices=("local", "openai", "minicpm"), default="local"
    )
    p.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--edge", action="store_true")
    p.add_argument(
        "--verify",
        action="store_true",
        help="Headless local synthetic browser exercise",
    )
    p.add_argument(
        "--attended",
        action="store_true",
        help="Guided offline microphone check on the practice card. Add --verify for generated audio.",
    )
    p.add_argument(
        "--question-model",
        type=Path,
        help="Require a second offline reading with a pinned Whisper model",
    )
    args = p.parse_args()
    if args.question_model and args.provider != "local":
        p.error("Whisper verification is only for local steering")
    if args.headless and not args.verify:
        p.error("Headless is for offline verification")
    if (args.attended or args.verify) and args.provider != "local":
        p.error("Browser verification is offline only")
    if not (args.tessdata / "eng.traineddata").is_file():
        p.error("Provide English Tesseract data")
    key = os.environ.pop("GLIDE_OPENAI_API_KEY", "")
    if args.provider == "local":
        if not args.model or not args.model.is_dir():
            p.error("Provide a local Vosk model with --model")
        from vosk import Model, SetLogLevel

        from .local_stream import LocalStream

        SetLogLevel(-2)
        model = Model(str(args.model.resolve()))

        verifier = None
        if args.question_model:
            from .steer_verify import Verifier

            verifier = Verifier(args.question_model)

        def factory():
            if verifier:
                from .checked_stream import CheckedStream

                return CheckedStream(model, verifier, consent=True)
            return LocalStream(model, consent=True)
    elif args.provider == "openai":
        if not key:
            p.error("Set GLIDE_OPENAI_API_KEY for hosted streaming")
        from .openai_stream import openai_stream

        def factory():
            return openai_stream(key, consent=True)
    else:
        from .minicpm_stream import minicpm_stream

        def factory():
            return minicpm_stream(consent=True)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=args.verify,
            args=["--disable-gpu"] if args.verify else [],
        )
        try:
            await run(browser, args, factory)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
