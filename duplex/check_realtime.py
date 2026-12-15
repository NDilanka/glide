"""Exercise the actual review UI and a loopback WebSocket, or a single hosted synthetic image."""

import argparse
import asyncio
import base64
import json
import os
import platform
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

from .realtime import MODEL, Preview, RealtimeReview, openai_socket


def hosted():
    key = os.environ.pop("GLIDE_OPENAI_API_KEY", "")
    if not key:
        raise SystemExit("Set GLIDE_OPENAI_API_KEY for the hosted synthetic check.")
    image = Image.new("RGB", (420, 150), "white")
    ImageDraw.Draw(image).text(
        (32, 38), "ORCHID 73", fill="black", font=ImageFont.load_default(size=55)
    )
    p = Preview.make("Read this image. Reply only with its word and number.", image)
    start = time.monotonic()
    try:
        chunks = list(
            RealtimeReview(p, lambda: openai_socket(key)).stream(
                p.question, (), threading.Event()
            )
        )
    except Exception as e:  # noqa: BLE001 - omit exception text and HTTP headers
        raise SystemExit("Hosted check failed (" + type(e).__name__ + ").") from None
    return {
        "transport": "OpenAI Realtime",
        "platform": platform.system(),
        "model": MODEL,
        "passed": " ".join("".join(chunks).upper().split()) == "ORCHID 73",
        "text_chunks": len(chunks),
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "synthetic_image": True,
    }


@contextmanager
def fixture(records, cancelled):
    from websockets.sync.client import connect
    from websockets.sync.server import serve

    def respond(ws):
        def emit(kind, **fields):
            ws.send(json.dumps({"type": kind, **fields}))

        emit("session.created", session={"type": "realtime"})
        payload = json.loads(ws.recv(timeout=5))
        records.append(payload)
        emit("response.created", response={"id": "r1"})
        emit("response.output_text.delta", response_id="r1", delta="Visible ")
        if len(records) > 1:
            if json.loads(ws.recv(timeout=8)) == {
                "type": "response.cancel",
                "response_id": "r1",
            }:
                cancelled.set()
            return
        emit("response.output_text.delta", response_id="r1", delta="Export")
        emit("response.output_text.done", response_id="r1", text="Visible Export")
        emit("response.done", response={"id": "r1", "status": "completed"})

    with serve(respond, "127.0.0.1", 0, close_timeout=1) as server:
        port = server.socket.getsockname()[1]
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield lambda: connect(f"ws://127.0.0.1:{port}", proxy=None, close_timeout=1)
        finally:
            server.shutdown()
            worker.join(2)


async def local(args):
    from playwright.async_api import async_playwright

    from observer.check import VIDEO

    from .room import run

    records = []
    cancelled = threading.Event()
    summary = {
        "transport": "scripted loopback WebSocket",
        "synthetic_video": True,
        "platform": platform.system(),
    }

    async def exercise(page):
        async def wait(expr):
            while not await page.evaluate(expr):
                await asyncio.sleep(0.04)

        await page.evaluate(VIDEO)
        await page.click("#share")
        await wait("at('view').textContent.includes('Export')")
        await page.fill("#question", "Find Export")
        await page.click("#ask")
        await wait("at('line').textContent.includes('Export')")
        await page.click("#preview")
        await page.click("#discard")
        await page.click("#preview")
        await wait("!at('confirm').disabled")
        await page.evaluate("() => {paint('Garden path');camera.requestFrame()}")
        await wait("!at('review').open && at('view').textContent.includes('Garden')")
        assert not records
        summary.update(local_and_discard_offline=True, stale_preview_cleared=True)
        await page.evaluate("() => {paint('Export as PDF');camera.requestFrame()}")
        await wait("at('view').textContent.includes('Export')")
        await page.click("#preview")
        await wait("!at('confirm').disabled")
        url = await page.locator("#snapshot").get_attribute("src")
        assert base64.b64decode(url.split(",")[1]).startswith(b"\x89PNG")
        await page.click("#confirm")
        await wait(
            "at('reply').textContent==='Visible Export' && at('state').textContent.startsWith('Review')"
        )
        assert len(records) == 1
        request = records[0]["response"]
        assert (
            request["conversation"] == "none"
            and not request["tools"]
            and request["output_modalities"] == ["text"]
        )
        assert request["input"] == [
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "Find Export"},
                    {"type": "input_image", "image_url": url},
                ],
            }
        ]
        assert await page.evaluate(
            "!at('snapshot').hasAttribute('src') && !at('pending').textContent"
        )
        summary.update(exact_payload=True, streamed_text=True)
        await page.click("#preview")
        await page.click("#confirm")
        await wait("at('reply').textContent==='Visible '")
        await page.click("#cancel")
        await wait(
            "at('state').textContent==='Reply stopped.' && !at('reply').textContent"
        )
        assert await asyncio.to_thread(cancelled.wait, 3)
        await page.click("#ask")
        await wait("at('line').textContent.includes('Export')")
        assert len(records) == 2
        await page.keyboard.press("Escape")
        await wait("at('state').textContent.startsWith('Session ended')")
        summary.update(
            cancel_observed=True,
            fresh_local_turn=True,
            requests=len(records),
            passed=True,
        )

    options = SimpleNamespace(
        verify=True,
        model=None,
        speech_model=None,
        tessdata=args.tessdata,
        spotter_model=None,
        allow_speech=False,
    )
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=True,
            args=["--disable-gpu"],
        )
        try:
            with fixture(records, cancelled) as connector:
                await run(browser, options, connector=connector, exercise=exercise)
        finally:
            await browser.close()
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hosted-synthetic", action="store_true")
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--tessdata", type=Path)
    args = parser.parse_args()
    if not args.hosted_synthetic and not args.tessdata:
        parser.error("Supply --tessdata for the loopback UI check")
    result = hosted() if args.hosted_synthetic else asyncio.run(local(args))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
