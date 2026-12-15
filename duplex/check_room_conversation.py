"""Drive the live conversation UI end to end, with generated video and simulated audio."""

import argparse
import asyncio
import json
import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playwright.async_api import async_playwright

from observer.check import VIDEO

from .check_session import OfflineAudio, feed
from .room import run


async def check(args):
    device = OfflineAudio()
    options = SimpleNamespace(
        verify=False,
        model=None,
        speech_model=args.model,
        tessdata=args.tessdata,
        spotter_model=None,
        allow_speech=True,
    )
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            channel="msedge" if args.edge else None,
            args=["--disable-gpu"],
        )
        try:
            with patch.dict(sys.modules, sounddevice=device):
                task = asyncio.create_task(run(browser, options))
                try:
                    async with asyncio.timeout(42):
                        while not browser.contexts or not browser.contexts[0].pages:
                            if task.done():
                                await task
                                raise AssertionError("Live panel closed before opening")
                            await asyncio.sleep(0.05)
                        page = browser.contexts[0].pages[0]
                        await page.wait_for_selector("#yield:enabled")
                        await page.evaluate(VIDEO)
                        assert (
                            await page.input_value("#yield") == "off"
                            and not device.active
                        )

                        async def wait(expr):
                            async with asyncio.timeout(10):
                                while not await page.evaluate(expr):
                                    await asyncio.sleep(0.04)

                        await page.focus("#yield")
                        await page.keyboard.press("End")
                        await wait("at('yield').dataset.active==='followup'")
                        assert not device.active
                        await page.click("#share")
                        await wait("at('view').textContent.includes('Export')")
                        await page.click("#mic")
                        await wait(
                            "at('state').textContent.includes('Microphone ready')"
                        )
                        await page.click("#speak")
                        await page.fill("#question", "find Export")
                        await page.click("#ask")
                        assert await asyncio.to_thread(device.rendered.wait, 8)
                        await asyncio.to_thread(feed, device, "followup-question")
                        assert device.interrupted.is_set()
                        await wait(
                            "at('draft').textContent==='what is on the screen' && at('reply').textContent.includes('Export')"
                        )
                        await page.keyboard.press("Escape")
                        await wait(
                            "ended && !stream && !at('reply').textContent && !at('draft').textContent && at('yield').disabled"
                        )
                        await page.close()
                        await task
                        for _ in range(50):
                            if not device.active:
                                break
                            await asyncio.sleep(0.02)
                        assert not device.active
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
        finally:
            await browser.close()
    return {
        "platform": platform.system(),
        "browser": "Edge" if args.edge else "Chromium",
        "hardware": False,
        "opt_in": True,
        "speaker_interrupted": True,
        "unaddressed_question": True,
        "answer_from_pixels": True,
        "escape_cleared": True,
        "capture_closed": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--repeat", type=int, choices=range(1, 21), default=1)
    settings = parser.parse_args()
    trials = []
    for _ in range(settings.repeat):
        try:
            trials.append(asyncio.run(check(settings)))
        except (AssertionError, TimeoutError) as error:
            trials.append({"failed": type(error).__name__})
    print(json.dumps(trials[0] if len(trials) == 1 else trials, indent=2))
    raise SystemExit(int(any("failed" in row for row in trials)))
