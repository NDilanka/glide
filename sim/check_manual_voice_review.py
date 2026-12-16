"""Replay hands-free and manual voice review in the offline Vale simulator."""

import argparse
import base64
import json
from pathlib import Path
from time import monotonic

from playwright.sync_api import sync_playwright

from duplex.check_steer_holdout import Case, _clip
from native.web_control.driver import Session, launch
from native.web_control.voice_check import _SYNTH
from native.web_control.voice_review import load_models

_PAUSE_MS = 2500


def verify(browser, models):
    if not __debug__:
        raise ValueError("Verification requires assertions enabled.")
    data = Path(__file__).with_name("desktop.html").read_bytes()
    session = Session(browser, data, "Vale Desktop", voice_models=models)
    page = session.page
    page.set_viewport_size({"width": 1250, "height": 1000})
    page.set_default_timeout(4000)
    page.evaluate(_SYNTH)
    app = page.frames[-1]
    app.locator('[data-target="launch-notes"]').click()
    app.locator('[data-target="note-coral"]').click()
    app.locator('[data-target="pin-note"]').wait_for()
    page.wait_for_timeout(350)
    before = app.evaluate("receipt()")
    assert not any(note["pinned"] for note in before["notes"])

    # Generate clips before opening the browser's bounded audio queue.
    clips = {}
    for phrase in (
        "where is the pin",
        "show the close",
        "actually the pin",
        "actually never mind",
    ):
        pcm = _clip(Case("manual", "slt", "quiet", (phrase,)), 21)
        # Retain 300 ms after each phrase, then let the test pace the silence.
        pcm = pcm[: -1800 * 48]
        clips[phrase] = (base64.b64encode(pcm).decode("ascii"), len(pcm) / 48000)

    closed = "tracks.every(track=>track.readyState==='ended')"
    idle = (
        "!planning && !armed && by('run').disabled && by('outline').hidden && " + closed
    )
    held = (
        "planning && !armed && by('run').disabled && "
        "!by('voice-done').hidden && !by('voice-done').disabled && "
        "by('voice-done').textContent==='Done speaking' && tracks.at(-1).readyState==='live'"
    )
    forbidden = {"end", "final", "error", "gap"}

    def wait(condition, *, must_be_active=False):
        started = monotonic()
        while not page.evaluate(condition):
            session.tick()
            if page.evaluate(condition):
                break
            if monotonic() - started > 18 or (
                must_be_active and page.evaluate("!planning && !armed && !task")
            ):
                raise RuntimeError(page.evaluate("by('review').textContent"))
            page.wait_for_timeout(25)
        return round((monotonic() - started) * 1000)

    def listen(*, manual):
        assert page.evaluate(idle)
        page.click("#speak")
        if manual:
            wait(held, must_be_active=True)
            assert page.evaluate(
                "by('speak').hidden && document.activeElement===by('voice-done')"
            )
        else:
            wait("by('speak').textContent==='Listening…'", must_be_active=True)
        assert session.voice.manual == manual
        assert not session.voice.sealed
        assert "Notes" in session.voice.targets.ambiguous
        assert {"Close", "Pin"} <= set(session.voice.targets.labels)

    def keep_listening(seconds):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            session.tick()
            assert page.evaluate(held), page.evaluate("by('review').textContent")
            assert not (forbidden & session.voice.observed)
            page.wait_for_timeout(20)

    def speak_manual(phrase):
        audio, duration = clips[phrase]
        page.evaluate("playClip", audio)
        keep_listening(duration)

    def finish_manually(continuation, *, keyboard=False):
        listen(manual=True)
        speak_manual("show the close")
        keep_listening(_PAUSE_MS / 1000)
        assert "speech" in session.voice.observed
        assert app.evaluate("receipt()") == before
        speak_manual(continuation)
        if keyboard:
            assert page.evaluate("document.activeElement===by('voice-done')")
            page.keyboard.press("Enter")
        else:
            page.click("#voice-done")
        assert page.evaluate(closed + " && !armed && by('run').disabled")
        assert app.evaluate("receipt()") == before
        return wait("armed || !planning")

    assert page.evaluate("!tracks.length && !by('manual').checked")
    listen(manual=False)
    page.evaluate("playClip", clips["where is the pin"][0])
    wait("armed", must_be_active=True)
    assert session.voice.name == "Pin"
    assert {"speech", "final", "end"} <= session.voice.observed
    assert page.evaluate(closed) and app.evaluate("receipt()") == before
    page.click("#stop")
    session.tick()
    assert page.evaluate(idle) and app.evaluate("receipt()") == before

    page.check("#manual")
    finish_manually("actually never mind")
    assert "end" in session.voice.observed and "final" not in session.voice.observed
    assert page.evaluate(idle) and app.evaluate("receipt()") == before

    delay = finish_manually("actually the pin", keyboard=True)
    assert page.evaluate(
        "armed && !by('run').disabled && document.activeElement===by('stop')"
    ), page.evaluate("by('review').textContent")
    assert session.voice.name == "Pin" and {"speech", "final", "end"} <= (
        session.voice.observed
    )
    assert page.evaluate(closed) and app.evaluate("receipt()") == before
    page.click("#run")
    assert session.tick() == "run"

    after = app.evaluate("receipt()")
    expected_notes = [
        dict(note, pinned=True) if note["id"] == "coral" else note
        for note in before["notes"]
    ]
    assert after["clicks"][:-1] == before["clicks"]
    assert after["clicks"][-1]["target"] == "pin-note"
    assert after["clicks"][-1]["app"] == "notes"
    assert {**after, "clicks": before["clicks"]} == {**before, "notes": expected_notes}
    assert page.evaluate(idle + " && by('review').textContent.startsWith('Completed.')")
    return {
        "synthetic": True,
        "browser_version": browser.version,
        "hands_free_reviewed": True,
        "pause_ms": _PAUSE_MS,
        "no_review_during_manual_pause": True,
        "mic_off_at_done": True,
        "keyboard_done": True,
        "late_cancellation": True,
        "corrected_target": True,
        "finish_to_review_ms": delay,
        "clicks_before_approval": 0,
        "approved_clicks": len(after["clicks"]) - len(before["clicks"]),
        "only_coral_pinned": True,
        "files_untouched": True,
        "downloads": len(after["downloads"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("speech-model", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--review-parakeet")
    args = parser.parse_args()
    args.headless = True
    models = load_models(
        args.speech_model, args.question_model, review_parakeet=args.review_parakeet
    )
    with sync_playwright() as engine:
        browser = launch(engine, args)
        try:
            result = verify(browser, models)
        finally:
            browser.close()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
