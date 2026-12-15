"""Attended window-sharing check with a separate disposable window. No recordings."""

import argparse
import asyncio
import json
import platform
import time
from pathlib import Path

from playwright.async_api import async_playwright
from .window import open_reader


async def check(args):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=False,
            channel="msedge" if args.edge else None,
            args=["--disable-gpu"],
        )
        app, close = await open_reader(browser, args.tessdata)
        receipt = {"platform": platform.system(), "hits": [], "ended": False}
        try:
            target = await browser.new_context(
                offline=True, service_workers="block", no_viewport=True
            )
            card = await target.new_page()
            await card.set_content("""<!doctype html><title>Glide test card</title>
                <style>body{background:white;color:#12382c;text-align:center;font:25px Arial;padding-top:12vh}
                h1{font: bold 58px Arial;color:#101010}</style>
                <p>Glide test card</p><h1>Waiting for check</h1><p>You can return to Find on screen.</p>""")
            await app.bring_to_front()
            await app.fill("#query", "Garden path")
            await app.evaluate("""() => {
            document.querySelector('header+p').textContent='Click Choose window and share only the Glide test card window. The check ends automatically.';
            query.readOnly=true;query.hidden=true;query.style.display="none";
            window.samples=[];
            const read=window.findLocal;
            window.findLocal=async(...a)=>{
                const t=performance.now();
                const boxes=await read(...a);
                window.samples.push({ms:Math.round(performance.now()-t),count:boxes.length});
                return boxes;
            };
            }""")
            receipt["picker_available"] = await app.evaluate(
                "typeof navigator.mediaDevices?.getDisplayMedia === 'function'"
            )
            async with asyncio.timeout(155):
                while not await app.evaluate("!!stream && video.readyState >= 2"):
                    if await app.evaluate("epoch>0 && !start.disabled"):
                        return receipt
                    await asyncio.sleep(0.15)
            receipt["scope"] = await app.evaluate(
                "stream.getVideoTracks()[0].getSettings().displaySurface"
            )
            await app.bring_to_front()
            # The query is invisible in the reader and absent from the first scene.
            async with asyncio.timeout(20):
                while not await app.evaluate(
                    "!!last && mark.hidden && window.samples.length>0 && window.samples.at(-1).count===0"
                ):
                    if await app.evaluate("!stream"):
                        return receipt
                    await asyncio.sleep(0.05)
            receipt["absent_refused"] = True
            for label in ("Garden path", "Meeting notes", "Winter garden"):
                await app.evaluate(
                    "s=>{query.value=s;query.dispatchEvent(new Event('input'));window.samples=[]}",
                    label,
                )
                now = time.monotonic()
                await card.locator("h1").evaluate("(h,s)=>h.textContent=s", label)
                async with asyncio.timeout(25):
                    while not await app.evaluate(
                        "!mark.hidden && !!stream && window.samples.at(-1)?.count===1"
                    ):
                        if await app.evaluate("!stream"):
                            return receipt
                        await asyncio.sleep(0.035)
                elapsed = round(1000 * (time.monotonic() - now))
                center = await app.evaluate(
                    "() => (parseFloat(mark.style.left)+parseFloat(mark.style.width)/2)/100"
                )
                if not 0.36 <= center <= 0.64:
                    raise ValueError("Unverified horizontal position")
                receipt["hits"].append(
                    {
                        "label": label,
                        "wait_ms": elapsed,
                        "center_check": True,
                        "ocr_calls": await app.evaluate("window.samples.slice(-12)"),
                    }
                )
                await asyncio.sleep(0.35)
            receipt["verified"] = True
        except TimeoutError:
            receipt["timeout"] = True
        finally:
            if not app.is_closed():
                receipt["ended"] = await app.evaluate(
                    "() => {end(); return !stream && !video.srcObject && mark.hidden && !last}"
                )
                if receipt.get("verified"):
                    await app.evaluate(
                        "say('Three labels verified. Sharing stopped. Closing this test…')"
                    )
                    await asyncio.sleep(2)
            await close()
            await browser.close()
            print(json.dumps(receipt, indent=2))
        return receipt


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--edge", action="store_true")
    p.add_argument("--tessdata", type=Path, required=True)
    p.add_argument("--attended", required=True, action="store_true")
    asyncio.run(check(p.parse_args()))
