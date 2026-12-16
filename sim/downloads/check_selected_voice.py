"""Replay a generated spoken correction while copying individually selected files."""

import argparse
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from playwright.sync_api import Page, sync_playwright

from duplex.check_steer_holdout import Case, _clip
from native.web_control.driver import launch
from native.web_control.voice_check import _SYNTH
from native.web_control.voice_review import load_models

from .driver import Session
from .source import SourceSet


def verify(browser, models):
    if not __debug__:
        raise RuntimeError("Run the browser check with assertions enabled.")
    with TemporaryDirectory(prefix="glide-selected-voice-") as temp:
        root = Path(temp).resolve()
        originals = root / "originals"
        originals.mkdir()
        folders = {k: root / k for k in ("Inbox", "Reports")}
        for folder in folders.values():
            folder.mkdir()
        paths = [
            originals / n
            for n in ("Travel_notes.txt", "Weather-Report.md", "Meeting_Plan.txt")
        ]
        payloads = [
            f"PRIVATE_FIXTURE_BODY_{i}\r\nCafé.\n".encode() for i in range(len(paths))
        ]
        for path, data in zip(paths, payloads, strict=True):
            path.write_bytes(data)
        sources = SourceSet(paths)
        labels = tuple(sorted(r.label for r in sources.rows))
        seen = []
        markers = ["PRIVATE_FIXTURE_BODY_", str(originals)] + [
            base64.b64encode(data).decode() for data in payloads
        ]

        class CheckedVerifier:
            def verify(self, pcm, names):
                seen.append(names)
                assert names == labels, "Unexpected vocabulary sent to the verifier."
                return models[1].verify(pcm, names)

        evaluate = Page.evaluate

        def check_page_input(page, expression, arg=None):
            assert not any(x in str(expression) or x in str(arg) for x in markers)
            assert expression != "download", (
                "Original file reached the download bridge."
            )
            if expression == "setup":
                assert arg["catalog"] == [
                    {
                        "key": r.key,
                        "label": r.label,
                        "filename": r.filename,
                        "size": r.size,
                    }
                    for r in sources.rows
                ]
            return evaluate(page, expression, arg)

        with patch.object(Page, "evaluate", check_page_input):
            session = Session(
                browser,
                folders,
                sources=sources,
                models=(models[0], CheckedVerifier()),
                delay=600,
            )
            try:
                report = _exercise(session, folders, paths, payloads)
                assert seen and all(names == labels for names in seen)
                assert not any(marker in session.page.content() for marker in markers)
                return dict(
                    report, browser_version=browser.version, source_content_private=True
                )
            finally:
                session.close()


def _exercise(session, folders, paths, payloads):
    page = session.page
    original, corrected, missing = session.catalog
    page.evaluate(_SYNTH)
    page.select_option("#folder", "Reports")
    expected = {}

    def check_files():
        assert not list(folders["Inbox"].iterdir())
        assert {
            p.name: p.read_bytes() for p in folders["Reports"].iterdir()
        } == expected

    def pump(until):
        end = monotonic() + 20
        while True:
            session.tick()
            check_files()
            if until():
                return
            if monotonic() >= end:
                raise AssertionError("Expected copy review did not arrive.")
            page.wait_for_timeout(20)

    def ready(row):
        assert page.evaluate(
            "key=>stage==='review' && armed && selected===key && !by('save').disabled && document.activeElement===by('stop')",
            row.key,
        )
        assert page.locator("#filename").inner_text() == row.filename

    def typed(row):
        page.fill("#request", "Save " + row.label)
        page.click("#prepare")
        session.tick()
        ready(row)
        check_files()

    def approve():
        page.click("#save")
        session.tick()
        assert session.pending is not None and page.evaluate("stage==='holding'")
        check_files()

    typed(original)
    page.evaluate("by('save').click()")
    session.tick()
    assert session.pending is None
    ready(original)
    approve()
    old = session.proposal
    old_payload = session.pending
    old_generation = session.generation

    # A separate speech gesture retires the approved original before its copy can commit.
    pcm = _clip(
        Case(
            "repair",
            "slt",
            "quiet",
            ("show the travel notes", "actually the weather report"),
            pause_ms=850,
        ),
        1,
    )
    page.click("#speak")
    pump(lambda: page.evaluate("by('speak').dataset.listening==='true'"))
    assert session.proposal is None and session.pending is None
    assert session.voice.labels == tuple(sorted(row.label for row in session.catalog))
    page.evaluate("playClip", base64.b64encode(pcm).decode())
    pump(lambda: page.evaluate("!planning"))
    assert {"speech", "final", "end"} <= session.voice.events, (
        "Spoken correction was withheld."
    )
    assert session.voice.name == corrected.label, (
        "Spoken correction identified the wrong original."
    )
    ready(corrected)
    assert page.evaluate("tracks.length===1 && tracks.every(t=>t.readyState==='ended')")
    assert session.generation > old_generation and session.saved == 0
    assert not session.supervisor.publish(old, *old_payload, session.catalog)
    check_files()
    approve()
    page.wait_for_timeout(session.delay + 30)
    assert page.evaluate("stage==='holding' && performance.now()>=readyAt")
    assert page.evaluate("claim", {"g": old_generation, "key": original.key}) is None
    assert (
        page.evaluate("claim", {"g": session.generation, "key": original.key}) is None
    )
    check_files()
    session.tick()
    expected[corrected.filename] = payloads[1]
    check_files()
    assert session.saved == 1 and page.evaluate("stage==='complete'")

    typed(original)
    approve()
    page.keyboard.press("Escape")
    session.tick()
    page.wait_for_timeout(session.delay + 30)
    session.tick()
    assert session.pending is None and page.evaluate("stage==='idle' && !armed")
    check_files()

    typed(missing)
    approve()
    paths[2].unlink()
    pump(lambda: page.evaluate("stage==='idle' && !armed && by('save').disabled"))
    assert session.saved == 1 and session.delivered == 0
    assert paths[0].read_bytes() == payloads[0] and paths[1].read_bytes() == payloads[1]
    return {
        "synthetic": True,
        "spoken_correction": True,
        "approved_copy_superseded": True,
        "stale_callbacks_blocked": True,
        "stop_and_missing_source_blocked": True,
        "files_before_corrected_approval": 0,
        "verified_copies": session.saved,
        "browser_downloads": session.delivered,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speech-model", required=True, type=Path)
    parser.add_argument("--question-model", required=True, type=Path)
    args = parser.parse_args()
    args.headless = True
    models = load_models(args.speech_model, args.question_model)
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            print(json.dumps(verify(browser, models)))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
