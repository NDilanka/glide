"""Replay generated speech against the moving offline download queue."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from duplex.check_steer_holdout import Case, _clip
from native.web_control.driver import launch
from native.web_control.voice_check import _SYNTH
from native.web_control.voice_review import load_models

from .catalog import CATALOG, FILES
from .driver import Session


def verify(browser, models):
    if not __debug__:
        raise ValueError("Verification requires assertions enabled.")
    with TemporaryDirectory(prefix="glide-download-voice-") as directory:
        folders = {name: Path(directory) / name for name in ("Inbox", "Reports")}
        for folder in folders.values():
            folder.mkdir()
        session = Session(browser, folders, models=models, delay=3500)
        try:
            return _exercise(session, folders)
        finally:
            session.close()


def _exercise(session, folders):
    page = session.page
    page.evaluate(_SYNTH)
    page.evaluate("""()=>{
        window.queueMoves=0;
        new MutationObserver(()=>queueMoves++).observe(by('rows'), {childList:true});
    }""")
    weather, calendar = (
        next(row for row in CATALOG if row.label == label)
        for label in ("Weather", "Calendar")
    )
    clips = {}
    for name, parts in (
        ("veto", ("show the weather", "actually never mind")),
        ("direct", ("show the weather",)),
        ("repair", ("show the weather", "actually the calendar")),
    ):
        pcm = _clip(Case("repair", "slt", "quiet", parts, pause_ms=850), 1)
        clips[name] = (base64.b64encode(pcm).decode("ascii"), len(pcm) / 48000)

    closed = "tracks.length>0 && tracks.every(t=>t.readyState==='ended')"

    def empty():
        assert session.saved == 0 and all(
            not any(folder.iterdir()) for folder in folders.values()
        ), "A file appeared before approval of the corrected request."

    def pump(condition, *, before_save=True):
        deadline = monotonic() + 22
        while True:
            session.tick()
            if before_save:
                empty()
            if condition():
                return
            if monotonic() >= deadline:
                raise AssertionError("Download voice check timed out.")
            page.wait_for_timeout(25)

    def listen(name):
        page.click("#speak")
        pump(lambda: page.evaluate("by('speak').dataset.listening==='true'"))
        assert page.evaluate("planning && !armed && by('save').disabled")
        page.evaluate("playClip", clips[name][0])

    def offered(row):
        pump(lambda: page.evaluate("armed || !planning"))
        assert session.voice.name == row.label
        assert {"speech", "final", "end"} <= session.voice.events
        assert page.evaluate(
            """key=>armed && !by('save').disabled && selected===key &&
            document.querySelector('[data-state=review]')?.dataset.key===key""",
            row.key,
        )
        assert page.evaluate(closed)

    # A complete manual utterance, including its late veto, must end without an offer.
    page.check("#manual")
    assert page.is_disabled("#extended")
    listen("veto")
    finish_at = monotonic() + clips["veto"][1]

    def manual_played():
        assert page.evaluate("planning && !armed && by('save').disabled")
        assert not session.voice.events & {"final", "end"}
        return monotonic() >= finish_at

    pump(manual_played)
    page.click("#voice-done")
    pump(lambda: page.evaluate("!planning"))
    assert page.evaluate("!armed && by('save').disabled && " + closed)
    assert "end" in session.voice.events and "final" not in session.voice.events

    page.uncheck("#manual")
    assert page.is_enabled("#extended") and not page.is_checked("#extended")
    page.select_option("#folder", "Reports")
    listen("direct")
    assert page.is_disabled("#extended") and page.is_disabled("#manual")
    offered(weather)
    assert page.is_enabled("#extended")
    assert session.delivered == 0
    page.click("#save")
    pump(lambda: session.pending is not None)
    assert page.evaluate("stage==='holding'") and session.delivered == 1
    old_proposal = session.proposal

    # Starting a fresh voice request interrupts a real, approved browser transfer.
    moves = page.evaluate("queueMoves")
    listen("repair")
    assert session.proposal is None and session.pending is None
    offered(calendar)
    assert page.evaluate("queueMoves") > moves
    assert session.proposal.generation > old_proposal.generation
    assert session.delivered == 1
    empty()
    page.click("#save")
    pump(lambda: page.evaluate("stage==='complete'"), before_save=False)

    assert session.saved == 1 and session.delivered == 2
    assert page.is_enabled("#extended")
    assert not any(folders["Inbox"].iterdir())
    saved = folders["Reports"] / calendar.filename
    assert list(folders["Reports"].iterdir()) == [saved]
    observed = saved.read_bytes()
    assert observed == FILES[calendar.key]
    return {
        "synthetic": True,
        "manual_veto": True,
        "automatic_correction": True,
        "queue_reordered": True,
        "approved_transfer_superseded": True,
        "files_before_corrected_save": 0,
        "files_saved": session.saved,
        "payload_sha256": hashlib.sha256(observed).hexdigest(),
        "saved_bytes_verified": True,
        "capture_closed": True,
    }


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speech-model", type=Path, required=True)
    parser.add_argument("--question-model", type=Path, required=True)
    parser.add_argument("--review-parakeet")
    args = parser.parse_args()
    args.headless = True
    models = load_models(
        args.speech_model, args.question_model, review_parakeet=args.review_parakeet
    )
    with sync_playwright() as engine:
        browser = launch(engine, args)
        try:
            report = verify(browser, models)
        finally:
            browser.close()
    print(json.dumps(report))


if __name__ == "__main__":
    main()
