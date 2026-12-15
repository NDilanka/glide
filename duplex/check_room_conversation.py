"""Drive the live conversation UI end to end, with generated video and simulated audio."""

import argparse
import asyncio
import json
import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from observer.check import VIDEO

from .check_session import OfflineAudio, feed
from .room import run


class CheckFailure(Exception):
    def __init__(self, stage, failure):
        super().__init__(stage)
        self.stage = stage
        self.failure = failure


async def check(args):
    if args.question_model:
        # Native bindings must survive the per-trial sys.modules patch.
        import importlib

        importlib.import_module(
            "pywhispercpp.model" if args.question_model.is_file() else "sherpa_onnx"
        )
    device = OfflineAudio()
    options = SimpleNamespace(
        verify=False,
        model=None,
        speech_model=args.model,
        tessdata=args.tessdata,
        spotter_model=None,
        question_model=args.question_model,
        allow_speech=True,
    )
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch(
                headless=True,
                channel="msedge" if args.edge else None,
                args=["--disable-gpu"],
            )
        except PlaywrightError as error:
            raise CheckFailure("launch browser", type(error).__name__) from None
        try:
            with patch.dict(sys.modules, sounddevice=device):
                task = asyncio.create_task(run(browser, options))
                stage = "open live panel"
                try:
                    async with asyncio.timeout(60):
                        while not browser.contexts or not browser.contexts[0].pages:
                            if task.done():
                                await task
                                raise AssertionError("Live panel closed before opening")
                            await asyncio.sleep(0.05)
                        page = browser.contexts[0].pages[0]
                        await page.wait_for_selector("#yield:enabled")
                        await page.evaluate(VIDEO)

                        async def wait(expr, *, timeout=10_000):
                            await page.wait_for_function(
                                f"() => ({expr})", timeout=timeout
                            )

                        stage = "verify audio opt-in defaults"
                        assert (
                            await page.input_value("#yield") == "off"
                            and not device.active
                        )

                        stage = "select playback interruption preference"
                        await page.focus("#yield")
                        await page.keyboard.press("End")
                        await wait(
                            "at('yield').dataset.active==='followup' && !at('yield').disabled"
                        )
                        assert not device.active

                        stage = "share window and read pixels"
                        await page.click("#share")
                        await wait("at('view').textContent.includes('Export')")

                        stage = "enable microphone and wait for recognition"
                        await page.evaluate(
                            """() => {
                                const show = window.display;
                                window.microphoneReady = false;
                                window.display = items => {
                                    if (items.some(item => item.kind === 'ready')) {
                                        window.microphoneReady = true;
                                    }
                                    show(items);
                                };
                            }"""
                        )
                        await page.click("#mic")
                        await wait(
                            "window.microphoneReady && at('mic').getAttribute('aria-pressed')==='true'",
                            timeout=20_000,
                        )

                        stage = "enable spoken replies and start playback"
                        await page.click("#speak")
                        await wait("at('speak').getAttribute('aria-pressed')==='true'")
                        await page.fill("#question", "find Export")
                        await page.click("#ask")
                        assert await asyncio.to_thread(device.rendered.wait, 8)

                        stage = "interrupt playback with spoken question"
                        await asyncio.to_thread(feed, device, "followup-question")
                        assert await asyncio.to_thread(device.interrupted.wait, 2)

                        stage = "show recognized question and answer"
                        await wait(
                            "at('draft').textContent==='what is on the screen' && at('reply').textContent.includes('Export')"
                        )

                        stage = "open and discard question correction"
                        await page.click("#edit")
                        assert (
                            await page.input_value("#revision")
                            == "what is on the screen"
                        )
                        await page.fill("#revision", "unsubmitted changes")
                        await page.click("#discardEdit")
                        assert await page.input_value("#revision") == ""

                        stage = "submit and show question correction"
                        await page.click("#edit")
                        await page.fill("#revision", "find Export")
                        await page.click("#retry")
                        await wait(
                            "at('draft').textContent==='find Export' && at('reply').textContent.includes('Export')"
                        )

                        stage = "review missed question suggestion without submitting"
                        await page.evaluate(
                            """items => {
                                const send = window.bridge;
                                window.reviewSubmissions = 0;
                                window.bridge = (action, ...args) => {
                                    if (action === 'submit') window.reviewSubmissions++;
                                    return send(action, ...args);
                                };
                                display(items);
                            }""",
                            [
                                {"kind": "unheard", "text": "missed", "target": None},
                                {
                                    "kind": "suggestion",
                                    "text": "which word is highlighted",
                                    "target": None,
                                },
                            ],
                        )
                        assert await page.evaluate("window.reviewSubmissions === 0")
                        assert await page.locator("#correction").is_hidden()
                        await page.click("#edit")
                        assert await page.locator("#correction").is_visible()
                        assert (
                            await page.input_value("#revision")
                            == "which word is highlighted"
                        )
                        assert await page.input_value("#question") == "find Export"
                        assert await page.evaluate("window.reviewSubmissions === 0")

                        stage = "clear private inputs and end with Escape"
                        await page.fill("#revision", "private draft")
                        await page.keyboard.press("Escape")
                        await wait(
                            "ended && !stream && !at('reply').textContent && !at('draft').textContent && at('yield').disabled && !at('question').value && !at('revision').value && at('correction').hidden"
                        )
                        assert await page.evaluate("window.reviewSubmissions === 0")

                        stage = "close capture"
                        await page.close()
                        await task
                        for _ in range(50):
                            if not device.active:
                                break
                            await asyncio.sleep(0.02)
                        assert not device.active
                except (AssertionError, TimeoutError, PlaywrightError) as error:
                    raise CheckFailure(stage, type(error).__name__) from None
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
        "local_correction": True,
        "local_suggestion_review": True,
        "question_verifier": bool(args.question_model),
        "escape_cleared": True,
        "capture_closed": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--question-model", type=Path)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--repeat", type=int, choices=range(1, 21), default=1)
    settings = parser.parse_args()
    trials = []
    for _ in range(settings.repeat):
        try:
            trials.append(asyncio.run(check(settings)))
        except CheckFailure as error:
            trials.append({"failed": error.failure, "stage": error.stage})
    print(json.dumps(trials[0] if len(trials) == 1 else trials, indent=2))
    raise SystemExit(int(any("failed" in row for row in trials)))
