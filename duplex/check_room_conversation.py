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
from voice.question_mode import add_question_mode, check_question_mode

from .check_session import OfflineAudio, feed
from .room import run
from .session import DuplexSession


class CheckFailure(Exception):
    def __init__(self, stage, failure):
        super().__init__(stage)
        self.stage = stage
        self.failure = failure


async def check(args):
    from voice.question_verifier import is_parakeet_directory

    review_only = args.direct_questions and is_parakeet_directory(args.question_model)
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
        cross_check=args.cross_check,
        direct_questions=args.direct_questions,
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
            original_submit = DuplexSession.submit
            submissions = 0

            def submit(session, *args, **kwargs):
                nonlocal submissions
                submissions += 1
                return original_submit(session, *args, **kwargs)

            with (
                patch.dict(sys.modules, sounddevice=device),
                patch.object(DuplexSession, "submit", submit),
            ):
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

                        before_spoken = submissions
                        stage = "interrupt playback with spoken question"
                        await asyncio.to_thread(feed, device, "followup-question")
                        assert await asyncio.to_thread(device.interrupted.wait, 2)

                        if review_only:
                            stage = "review Parakeet wording before any answer"
                            await wait(
                                "at('edit').textContent==='Review wording' && !at('edit').hidden"
                            )
                            assert (
                                await page.text_content("#draft")
                                == "what is on the screen"
                            )
                            assert await page.text_content("#reply") == ""
                            assert submissions == before_spoken
                            await page.click("#edit")
                            assert (
                                await page.input_value("#revision")
                                == "what is on the screen"
                            )
                            assert submissions == before_spoken
                            await page.click("#retry")
                        stage = "show recognized question and answer"
                        await wait(
                            "at('draft').textContent==='what is on the screen' && at('reply').textContent.includes('Export')"
                        )

                        if review_only:
                            assert submissions == before_spoken + 1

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

                        stage = "preserve prior question if listening is cancelled"
                        assert await page.evaluate("""() => {
                            display([{kind:"yield",text:"Listening",voiceEpoch}]);
                            invalidateFollowup();
                            return at('draft').textContent==='find Export' && !at('edit').hidden &&
                                at('reply').textContent.includes('Export') && !at('state').textContent;
                        }""")
                        stage = "review missed question suggestion without submitting"
                        before_review = submissions
                        await page.evaluate(
                            """items => {
                                window.oldBatch = items.map(item=>({...item,voiceEpoch}));
                                display(window.oldBatch);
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
                        assert submissions == before_review
                        assert await page.locator("#correction").is_hidden()
                        await page.click("#edit")
                        assert await page.locator("#correction").is_visible()
                        assert (
                            await page.input_value("#revision")
                            == "which word is highlighted"
                        )
                        assert await page.input_value("#question") == "find Export"
                        assert submissions == before_review

                        for setting in ("speak", "yield", "mic"):
                            stage = f"revoke {setting}"
                            await page.fill("#revision", "discard on revoke")
                            if setting == "yield":
                                await page.focus("#yield")
                                await page.keyboard.press("Home")
                                await wait(
                                    "at('yield').dataset.active==='off' && !at('yield').disabled"
                                )
                            else:
                                await page.click("#" + setting)
                                await wait(
                                    f"at('{setting}').getAttribute('aria-pressed')==='false' && !at('{setting}').disabled"
                                )
                            stage = f"clear after {setting} off"
                            await wait(
                                "at('correction').hidden && !at('draft').textContent && !at('revision').value && at('edit').hidden"
                            )
                            stage = f"restore {setting}"
                            if setting == "mic":
                                await page.evaluate("window.microphoneReady = false")
                            if setting == "yield":
                                await page.focus("#yield")
                                await page.keyboard.press("End")
                                await wait(
                                    "at('yield').dataset.active==='followup' && !at('yield').disabled"
                                )
                            else:
                                await page.click("#" + setting)
                                await wait(
                                    f"at('{setting}').getAttribute('aria-pressed')==='true' && !at('{setting}').disabled"
                                )
                            if setting == "mic":
                                await wait("window.microphoneReady", timeout=20_000)
                            stage = f"replay late event after {setting} change"
                            assert await page.evaluate("""() => {
                                display(window.oldBatch);
                                return at('edit').hidden && !at('draft').textContent && !at('revision').value;
                            }""")
                            await page.evaluate("""() => {
                                window.oldBatch = window.oldBatch.map(item=>({...item,voiceEpoch}));
                                display(window.oldBatch);
                            }""")
                            await page.click("#edit")
                            assert (
                                await page.input_value("#revision")
                                == "which word is highlighted"
                            )
                            assert await page.input_value("#question") == "find Export"
                            assert submissions == before_review

                        stage = "show device failure and clear the pending suggestion"
                        assert await page.evaluate("""() => {
                            display([{kind:"error", text:"Microphone obsolete.", micEpoch:micEpoch-1}]);
                            if(at('mic').getAttribute('aria-pressed')!=='true' ||
                               at('correction').hidden || !at('revision').value)return false;
                            display([{kind:"error", text:"Microphone unavailable.", micEpoch}]);
                            return at('state').textContent==='Microphone unavailable.' &&
                                at('mic').getAttribute('aria-pressed')==='false' &&
                                at('correction').hidden && !at('revision').value && !at('draft').textContent;
                        }""")
                        stage = "clear private inputs and end with Escape"
                        await page.fill("#question", "private draft")
                        await page.keyboard.press("Escape")
                        await wait(
                            "ended && !stream && !at('reply').textContent && !at('draft').textContent && at('yield').disabled && !at('question').value && !at('revision').value && at('correction').hidden"
                        )
                        assert submissions == before_review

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
        "cross_check": args.cross_check,
        "direct_questions": args.direct_questions,
        **({"spoken_draft_required_explicit_submit": True} if review_only else {}),
        "revocation_clears_suggestions": True,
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
    add_question_mode(parser)
    settings = parser.parse_args()
    check_question_mode(parser, settings)
    trials = []
    for _ in range(settings.repeat):
        try:
            trials.append(asyncio.run(check(settings)))
        except CheckFailure as error:
            trials.append({"failed": error.failure, "stage": error.stage})
    print(json.dumps(trials[0] if len(trials) == 1 else trials, indent=2))
    raise SystemExit(int(any("failed" in row for row in trials)))
