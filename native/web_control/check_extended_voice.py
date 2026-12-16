"""Exercise a generated soft correction and a cancellation after a noisy pause."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
from time import monotonic

from playwright.sync_api import sync_playwright

from duplex.check_steer_holdout import Case, _clip

from .driver import HERE, Session, launch
from .voice_check import _SYNTH, _opened
from .voice_review import load_models

PAUSE_MS = 1150


def check(session):
    if not __debug__:
        raise RuntimeError("Run the check with assertions enabled.")
    page = session.page
    page.set_viewport_size({"width": 1024, "height": 800})
    page.evaluate(_SYNTH)
    session.eval_app(
        "globalThis.clicks=[];document.addEventListener('click',e=>clicks.push(e.target.id),true)"
    )
    assert page.is_visible("#extended") and not page.is_checked("#extended")
    page.check("#extended")
    page.check("#manual")
    assert page.is_disabled("#extended")
    page.uncheck("#manual")
    assert page.is_enabled("#extended") and page.is_checked("#extended")
    digest = hashlib.sha256()

    def wait(predicate, *, before=False):
        start = monotonic()
        while not page.evaluate(predicate):
            if monotonic() - start > 19:
                raise TimeoutError("No decision before the extended voice test deadline.")
            session.tick()
            if before:
                assert page.evaluate("!armed && by('run').disabled")
            page.wait_for_timeout(20)

    def speak(suffix):
        pcm = _clip(
            Case("repair", "slt", "fan", ("show the menu", suffix), pause_ms=PAUSE_MS),
            27,
        )
        digest.update(len(pcm).to_bytes(8, "little"))
        digest.update(pcm)
        page.click("#speak")
        wait("by('speak').dataset.listening==='true'", before=True)
        assert session.voice.extended_pauses and not session.voice.manual
        assert page.is_disabled("#manual") and page.is_disabled("#extended")
        started = monotonic()
        page.evaluate("playClip", base64.b64encode(pcm).decode())
        # _clip retains 2100 ms of room noise after the second phrase.
        until = started + len(pcm) / 48000 - 2.15
        while monotonic() < until:
            session.tick()
            assert page.evaluate("planning && !armed && by('run').disabled")
            page.wait_for_timeout(20)
        wait("!planning")
        assert "end" in session.voice.observed
        assert not (session.voice.observed & {"gap", "error"})
        assert page.evaluate("tracks.every(t=>t.readyState==='ended')")
        assert page.is_enabled("#extended") and not session.eval_app("clicks")

    speak("actually never mind")
    assert page.is_disabled("#run") and "final" not in session.voice.observed
    speak("actually the toolbar")
    assert page.is_enabled("#run") and session.voice.name == "Toolbar"
    assert not _opened(session) and not session.eval_app("clicks")
    page.click("#run")
    session.tick()
    assert _opened(session) and session.eval_app("clicks") == ["toolbar"]
    return {
        "synthetic": True,
        "browser_version": session.context.browser.version,
        "pcm_sha256": digest.hexdigest(),
        "pause_ms": PAUSE_MS,
        "no_premature_review": True,
        "late_cancellation": True,
        "toolbar_verified": True,
        "manual_exclusive": True,
        "capture_closed": True,
        "clicks_before_approval": 0,
        "clicks_after_approval": 1,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("speech-model", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.headless = True
    models = load_models(args.speech_model, args.question_model)
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            session = Session(
                browser, (HERE / "desk.html").read_bytes(), "Voice review", voice_models=models
            )
            print(json.dumps(check(session), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
