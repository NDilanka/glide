"""Read one selected surface in an isolated browser. No input delivery."""

import argparse
import asyncio
import base64
import io
import json
from pathlib import Path

from PIL import Image
from playwright.async_api import Error, async_playwright

from .realtime_gguf import GGUFReview
from .session import DuplexSession

PAGE = Path(__file__).with_name("room.html").resolve().as_uri()


def decode_frame(data):
    if data is None:
        return None
    if type(data) is not str or len(data) > 6_000_000:
        raise ValueError("Frame too large")
    with Image.open(
        io.BytesIO(base64.b64decode(data, validate=True)), formats=["PNG"]
    ) as img:
        if img.width > 1280 or img.height > 800:
            raise ValueError("Unexpected dimensions")
        return img.convert("RGB")


async def verify(page):
    async def wait(expression):
        while not await page.evaluate(expression):
            await asyncio.sleep(0.04)

    from observer.check import VIDEO

    await page.evaluate(VIDEO)
    assert await page.evaluate(
        "!permissionRequests && !stream && ['mic','speak'].every(k=>at(k).getAttribute('aria-pressed')==='false')"
    )
    await page.evaluate("surface='monitor'")
    await page.click("#share")
    await wait("camera.readyState==='ended' && !stream")
    await page.evaluate("surface='window'")
    await page.click("#share")
    await wait("at('view').textContent.includes('Export')")
    await page.fill("#question", "Find Export")
    await page.click("#ask")
    await wait(
        "at('line').textContent.includes('Export') && at('reply').textContent.includes('Export')"
    )
    await page.evaluate("() => {paint('Garden path');camera.requestFrame()}")
    await wait(
        "at('view').textContent.includes('Garden') && !at('line').textContent && !at('reply').textContent"
    )
    await page.keyboard.press("Escape")
    await wait("at('state').textContent.startsWith('Session ended')")
    assert await page.evaluate(
        "camera.readyState==='ended' && !stream && !video.srcObject && !at('question').value && ['view','draft','line','reply'].every(k=>!at(k).textContent)"
    )
    print(
        json.dumps(
            {
                "passed": True,
                "synthetic_video": True,
                "monitor_rejected": True,
                "ocr_review": True,
                "changed_view_cleared": True,
                "escape_revoked": True,
            }
        )
    )


async def run(browser, args):
    ctx = await browser.new_context(
        offline=True, accept_downloads=False, service_workers="block"
    )

    async def route(request):
        if request.request.url == PAGE and request.request.is_navigation_request():
            await request.continue_()
        else:
            await request.abort()

    await ctx.route("**/*", route)
    page = await ctx.new_page()
    await page.goto(PAGE)
    if page.url != PAGE:
        raise RuntimeError("Conversation page failed to load")
    provider = (
        GGUFReview(args.planner_python, args.model)
        if args.model and not args.verify
        else None
    )
    session = DuplexSession(
        args.speech_model,
        args.tessdata,
        provider=provider,
        spotter_model=args.spotter_model,
    )
    closed = asyncio.Event()
    sharing = False
    frame = None

    def finish(*_):
        nonlocal frame
        if not closed.is_set():
            closed.set()
            frame = None
            session.close()

    async def handle(source, op, value=None):
        nonlocal sharing
        if (
            source["page"] != page
            or source["frame"] != page.main_frame
            or page.url != PAGE
        ):
            raise ValueError("Unknown frame")
        if closed.is_set():
            return
        if op == "end":
            finish()
        elif op == "start" and not sharing:
            sharing = True
            session.start_screen(lambda: frame, interval=0.20)
        elif op == "submit":
            session.submit(value)
        elif op == "cancel":
            session.cancel()
        elif (
            op == "mic"
            and args.speech_model
            and type(value) is bool
            and not args.verify
        ):
            if value:
                session.enable_microphone(consent=True)
            else:
                session.disable_microphone()
        elif op == "speak" and args.allow_speech and not args.verify:
            session.set_speech(value)
        else:
            raise ValueError("Unavailable operation")

    async def pump():
        nonlocal frame
        loop = asyncio.get_running_loop()
        next_frame = 0
        while not closed.is_set():
            if sharing and loop.time() >= next_frame:
                data = await page.evaluate("readPixels()")
                if closed.is_set():
                    break
                frame = decode_frame(data)
                del data
                next_frame = loop.time() + 0.25
            items = [
                {
                    "kind": e.kind,
                    "text": e.text,
                    "target": e.tool.target if e.tool else "",
                }
                for e in session.poll()
            ]
            if items:
                await page.evaluate("items=>display(items)", items)
            await asyncio.sleep(0.045)
        if not args.verify and not page.is_closed():
            await page.wait_for_event("close", timeout=0)

    page.on("close", finish)
    page.on("crash", finish)
    page.on("framenavigated", lambda f: finish() if f == page.main_frame else None)
    page.on("popup", lambda child: asyncio.create_task(child.close()))
    try:
        await page.expose_binding("bridge", handle)
        await page.evaluate(
            """([mic,tts,model])=>{
            at('mic').disabled=!mic;at('speak').disabled=!tts;
            at('mode').textContent=model?'Local model · review only':'Local label lookup';
        }""",
            [bool(args.speech_model), args.allow_speech, bool(provider)],
        )
        if args.verify:
            async with asyncio.timeout(35):
                await asyncio.gather(pump(), verify(page))
        else:
            await pump()
    except Error:
        if args.verify or not page.is_closed():
            raise
    finally:
        finish()
        await ctx.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in [
        "model",
        "planner-python",
        "speech-model",
        "spotter-model",
        "tessdata",
    ]:
        parser.add_argument("--" + name, type=Path, required=name == "tessdata")
    for name in ["allow-speech", "edge", "verify", "headless"]:
        parser.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    if bool(args.model) != bool(args.planner_python):
        parser.error("Pass --model and --planner-python together")
    if args.headless and not args.verify:
        parser.error("Headless mode is for --verify only")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=args.headless or args.verify,
            args=["--disable-gpu"] if args.verify else [],
        )
        try:
            await run(browser, args)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
