"""Replay a generated button request inside Vale Notes with an independent receipt."""

import argparse
import base64
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from native.web_control.driver import Session, launch
from native.web_control.voice_check import _SYNTH
from native.web_control.voice_review import load_models
from voice.test_followup import synthesize_question


def verify(browser, models):
    if not __debug__:
        raise ValueError("Verification requires assertions enabled.")
    data = Path(__file__).with_name("desktop.html").read_bytes()
    session = Session(browser, data, "Vale Desktop", voice_models=models)
    page = session.page
    page.set_viewport_size({"width": 1250, "height": 1000})
    page.evaluate(_SYNTH)
    app = page.frames[-1]
    # Establish one selected note. The desktop and dock both offer Notes.
    app.locator('[data-target="launch-notes"]').click()
    app.locator('[data-target="note-coral"]').click()
    app.locator('[data-target="pin-note"]').wait_for()
    page.wait_for_timeout(350)
    before = app.evaluate("receipt()")
    assert not any(row["pinned"] for row in before["notes"])
    clip = base64.b64encode(
        synthesize_question(24000, "where is the pin", "slt")
    ).decode("ascii")

    def wait(condition):
        deadline = time.monotonic() + 20
        while not page.evaluate(condition):
            session.tick()
            if time.monotonic() > deadline or page.evaluate(
                "!armed && !planning && !task"
            ):
                raise RuntimeError(page.evaluate("by('review').textContent"))
            page.wait_for_timeout(30)

    page.click("#speak")
    wait("by('speak').textContent==='Listening…'")
    assert "Notes" in session.voice.targets.ambiguous
    page.wait_for_timeout(180)
    page.evaluate("playClip", clip)
    wait("armed")
    assert session.voice.name == "Pin"
    assert page.evaluate("tracks.length===1 && tracks[0].readyState==='ended'")
    assert app.evaluate("receipt()") == before
    page.click("#run")
    session.tick()
    after = app.evaluate("receipt()")
    assert [n["id"] for n in after["notes"] if n["pinned"]] == ["coral"]
    assert len(after["clicks"]) == len(before["clicks"]) + 1
    assert after["files"] == before["files"] and not after["downloads"]
    assert page.evaluate(
        "!armed && by('run').disabled && by('review').textContent.startsWith('Completed.')"
    )
    return {
        "synthetic": True,
        "browser_version": browser.version,
        "setup_clicks": len(before["clicks"]),
        "ambiguous_notes_excluded": True,
        "tracks_stopped": True,
        "unchanged_before_run": True,
        "approved_clicks": len(after["clicks"]) - len(before["clicks"]),
        "only_coral_pinned": True,
        "files_untouched": True,
        "downloads": len(after["downloads"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speech-model", required=True)
    parser.add_argument("--question-model", required=True)
    parser.add_argument("--review-parakeet")
    args = parser.parse_args()
    args.headless = True
    models = load_models(
        args.speech_model, args.question_model, review_parakeet=args.review_parakeet
    )
    with sync_playwright() as engine:
        browser = launch(engine, args)
        try:
            print(json.dumps(verify(browser, models), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
