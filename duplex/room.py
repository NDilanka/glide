"""Read one selected surface in an isolated browser. No input delivery."""

import argparse
import asyncio
import base64
import io
import json
import os
from functools import partial
from pathlib import Path

from PIL import Image
from playwright.async_api import Error, async_playwright

from voice.question_mode import add_question_mode, check_question_mode
from voice.question_verifier import is_parakeet_directory

from .realtime import Preview, RealtimeReview, openai_socket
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


async def wait_for_microphone_close(voice, closed):
    """Keep the button pending while the revoked input thread owns the device."""
    while not closed.is_set():
        if await asyncio.to_thread(voice.wait_for_input_stop, 0.25):
            return


async def run(browser, args, *, connector=None, exercise=None):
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
        question_model=getattr(args, "question_model", None),
        cross_check=getattr(args, "cross_check", False),
        direct_questions=getattr(args, "direct_questions", False),
    )
    if getattr(args, "cross_check", False):
        await page.evaluate("""() => {
            at('hint').textContent = "Two local recognizers check spoken follow-ups. Review disagreements before asking.";
            at('yield').dataset.crossCheck = 'on';
        }""")
    if getattr(args, "direct_questions", False):
        await page.evaluate(
            """draftOnly => {
            const mode = at('yield');
            mode.dataset.directQuestions = draftOnly ? 'review' : 'on';
            if (draftOnly) mode.querySelector('[value="followup"]').textContent = 'Quiet and draft my question';
        }""",
            is_parakeet_directory(args.question_model),
        )
    closed = asyncio.Event()
    sharing = False
    voice_epoch = 0
    frame = None
    preview = None

    def finish(*_):
        nonlocal frame, preview
        if not closed.is_set():
            closed.set()
            frame = None
            preview = None
            session.close()

    async def handle(source, op, value=None, epoch=None):
        nonlocal sharing, preview, voice_epoch
        if (
            source["page"] != page
            or source["frame"] != page.main_frame
            or page.url != PAGE
        ):
            raise ValueError("Unknown frame")
        if closed.is_set():
            return
        if op in {"mic", "speak", "yield", "cancel"}:
            if type(epoch) is not int or epoch <= voice_epoch:
                raise ValueError("Obsolete audio setting")
            voice_epoch = epoch
        if op == "end":
            finish()
        elif op == "start" and not sharing:
            sharing = True
            session.start_screen(lambda: frame, interval=0.20)
        elif op == "submit":
            preview = None
            session.submit(value)
        elif op == "cancel":
            preview = None
            session.cancel()
        elif op == "preview" and connector and sharing:
            preview = Preview.make(value, frame)
            return preview.png
        elif op == "withdraw":
            preview = None
        elif op == "send" and connector and sharing:
            approved, preview = preview, None
            fresh = decode_frame(value["pixels"])
            if not approved or not approved.matches(value["question"], fresh):
                raise ValueError("The preview changed.")
            if (
                session.submit(
                    approved.question,
                    provider=RealtimeReview(approved, connector),
                    expected_pixels=approved.digest,
                )
                is None
            ):
                raise ValueError("Wait for a new screen reading.")
        elif (
            op == "mic"
            and args.speech_model
            and type(value) is bool
            and not args.verify
        ):
            if value:
                session.enable_microphone(consent=True, mic_epoch=epoch)
            else:
                session.disable_microphone(mic_epoch=epoch)
                # Keep the toggle unavailable until the old input device has
                # closed. The event loop must remain free to process End.
                await wait_for_microphone_close(session.voice, closed)
        elif op == "speak" and args.allow_speech and not args.verify:
            session.set_speech(value)
        elif (
            op == "yield"
            and args.allow_speech
            and args.speech_model
            and not args.verify
        ):
            if value not in ("quiet", "followup", "off"):
                raise ValueError("Unknown playback preference")
            session.set_yield_on_voice(value != "off", followups=value == "followup")
        else:
            raise ValueError("Unavailable operation")

    async def pump():
        nonlocal frame, preview
        loop = asyncio.get_running_loop()
        next_frame = 0
        while not closed.is_set():
            if sharing and loop.time() >= next_frame:
                data = await page.evaluate("readPixels()")
                if closed.is_set():
                    break
                frame = decode_frame(data)
                if preview and not preview.matches(preview.question, frame):
                    preview = None
                    await page.evaluate("dismissPreview()")
                del data
                next_frame = loop.time() + 0.25
            items = [
                {
                    "kind": e.kind,
                    "voiceEpoch": voice_epoch,
                    "micEpoch": e.mic_epoch,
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
        if connector:
            await page.evaluate("enableRemote()")
        await page.evaluate(
            """([mic,tts,model])=>{
            at('mic').disabled=!mic;at('speak').disabled=!tts;
            at('yield').disabled=!(mic && tts);
            at('mode').textContent=model?'Local model · review only':'Local label lookup';
        }""",
            [bool(args.speech_model), args.allow_speech, bool(provider)],
        )
        if args.verify:
            async with asyncio.timeout(35):
                await asyncio.gather(pump(), (exercise or verify)(page))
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
        "question-model",
        "tessdata",
    ]:
        parser.add_argument("--" + name, type=Path, required=name == "tessdata")
    for name in ["allow-speech", "edge", "verify", "headless", "realtime"]:
        parser.add_argument("--" + name, action="store_true")
    add_question_mode(parser)
    args = parser.parse_args()
    check_question_mode(parser, args)
    if bool(args.model) != bool(args.planner_python):
        parser.error("Pass --model and --planner-python together")
    if args.headless and not args.verify:
        parser.error("Headless mode is for --verify only")
    connector = None
    if args.realtime and not args.verify:
        key = os.environ.pop("GLIDE_OPENAI_API_KEY", "")
        if not key:
            parser.error("Set GLIDE_OPENAI_API_KEY for optional Realtime review.")
        connector = partial(openai_socket, key)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=args.headless or args.verify,
            args=["--disable-gpu"] if args.verify else [],
        )
        try:
            await run(browser, args, connector=connector)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
