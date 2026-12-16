"""Test a referred sample through a real browser delivery and isolated Writer."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from native.word_heading import read_back

from . import document
from .catalog import FILES
from .check import snapshot, wait
from .driver import Session, launch


def check(browser, *, portable=False):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    if not portable and not document.available():
        raise RuntimeError("This check requires Linux and LibreOffice Writer.")
    with TemporaryDirectory(prefix="glide-writer-review-") as tmp:
        root = Path(tmp)
        destinations = {name: root / name for name in ("Inbox", "Reports")}
        for path in destinations.values():
            path.mkdir()
        session = Session(
            browser, destinations, delay=80, documents=True, portable=portable
        )
        assert session.writer.portable == portable
        try:
            return _exercise(session, browser.version, root)
        finally:
            session.close()


def _exercise(session, version, root):
    page = session.page
    writer = session.writer
    assert writer is not None
    render = "render_portable" if writer.portable else "render"
    engine = "Glide’s built-in DOCX writer" if writer.portable else "LibreOffice Writer"
    errors = []
    page.on("pageerror", lambda *_: errors.append(True))
    folder = root / "Reports"

    def submit(text):
        page.fill("#request", text)
        page.click("#prepare")
        session.tick()

    def save(label):
        key = label.casefold()
        submit("Save " + label)
        assert page.inner_text("#filename") == key + ".txt"
        page.click("#save")
        session.tick()
        wait(session, lambda: page.evaluate("stage==='complete'"))
        assert page.is_visible("#make-document")
        assert (folder / (key + ".txt")).read_bytes() == FILES[key]

    def review(name, *, typed=False):
        key = name.casefold()
        if typed:
            submit("Could you make a Word document from that file?")
        else:
            page.click("#make-document")
            session.tick()
        assert page.evaluate(
            "armed && stage==='review' && document.activeElement===by('stop')"
        )
        assert page.is_visible("#document-details")
        assert engine in page.inner_text("#review")
        assert page.inner_text("#document-source") == key + ".txt"
        assert page.inner_text("#document-destination") == "Reports"
        assert page.inner_text("#filename") == key + ".docx"
        assert page.inner_text("#document-style") == "Title · Heading 1"
        assert page.inner_text("#document-title") == name
        body = FILES[key].decode().splitlines()[-1]
        assert page.inner_text("#document-body") == body
        assert writer._job is None and page.is_enabled("#save")
        page.evaluate("by('save').click()")
        session.tick()
        assert writer._job is None and page.is_enabled("#save")

    def start():
        page.click("#save")
        session.tick()
        assert page.evaluate("stage==='writing' && by('save').disabled")
        assert writer._job is not None
        return writer._job

    def unarmed():
        return page.evaluate("!armed && by('save').disabled && stage==='idle'")

    assert not page.is_visible("#make-document")
    submit("Turn it into a document")
    assert unarmed() and not snapshot(root)
    page.select_option("#folder", "Reports")
    save("Weather")
    review("Weather")
    page.keyboard.press("Escape")
    session.tick()
    assert unarmed() and page.is_visible("#make-document")

    # Replacement at the same path, even with identical bytes, is stale.
    review("Weather", typed=True)
    source = folder / "weather.txt"
    source.rename(folder / "previous.txt")
    source.write_bytes(FILES["weather"])
    page.click("#save")
    session.tick()
    assert unarmed() and writer._job is None and not (folder / "weather.docx").exists()
    assert page.is_hidden("#make-document")

    save("Calendar")
    before = snapshot(root)
    # A completed Worker result must stay private until a fresh UI snapshot.
    review("Calendar")
    delayed = start()
    payload = delayed.result(timeout=25)
    assert len(payload) and snapshot(root) == before
    page.keyboard.press("Escape")
    session.tick()
    assert unarmed() and snapshot(root) == before

    # Simulate a native operation that returns late despite cancellation.
    entered, release = Event(), Event()

    def reluctant_renderer(artifact, stop):
        entered.set()
        release.wait(4)
        assert stop.is_set()
        return payload

    with patch.object(document, render, side_effect=reluctant_renderer):
        review("Calendar")
        job = start()
        assert entered.wait(2)
        page.locator("#stop").hover()
        page.mouse.down()
        session.tick()
        release.set()
        job.result(timeout=4)
        page.mouse.up()
        session.tick()
        assert unarmed() and snapshot(root) == before

    # Change the desktop between the backend completing and the final claim.
    review("Calendar")
    with patch.object(document, render, return_value=payload):
        start().result(timeout=2)
        page.evaluate("by('document-body').textContent='Changed'")
        session.tick()
        assert unarmed() and snapshot(root) == before

    # A pre-existing destination must survive even a valid approval.
    document_path = folder / "calendar.docx"
    document_path.write_bytes(b"keep the earlier file")
    review("Calendar")
    with patch.object(document, render, return_value=payload):
        start().result(timeout=2)
        session.tick()
        assert unarmed() and document_path.read_bytes() == b"keep the earlier file"

    save("Travel")
    before = snapshot(root)
    review("Travel", typed=True)
    page.evaluate("rotate()")
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("document.activeElement===by('save')")
    page.keyboard.press("Enter")
    session.tick()
    assert page.evaluate("stage==='writing'")
    wait(session, lambda: page.evaluate("stage==='complete'"), seconds=30)
    output = folder / "travel.docx"
    body = FILES["travel"].decode().splitlines()[-1]
    read_back(output, "Travel", body, formatted=True)
    actual = output.read_bytes()
    assert snapshot(root) == {**before, "Reports/travel.docx": actual}
    assert writer.published == 1 and session.saved == 3 and not errors
    assert page.is_hidden("#make-document")
    submit("Turn it into a document")
    assert unarmed() and writer._job is None
    return {
        "synthetic": True,
        "browser_version": version,
        "browser_deliveries": session.delivered,
        "saved_samples": session.saved,
        "published_documents": writer.published,
        "writer_invoked": not writer.portable,
        "portable_docx": writer.portable,
        "heading_and_body_read_back": True,
        "output_bytes": len(actual),
        "payload_sha256": hashlib.sha256(actual).hexdigest(),
        "reference_without_source_refused": True,
        "source_replacement_refused": True,
        "untrusted_approval_refused": True,
        "late_stop_prevented_publication": True,
        "held_stop_prevented_publication": True,
        "changed_review_refused": True,
        "existing_document_preserved": True,
        "same_folder_only": True,
        "typed_followup": True,
        "reference_consumed": True,
        "keyboard_approval": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument(
        "--portable", action="store_true", help="Use only Glide's built-in DOCX writer."
    )
    args = parser.parse_args()
    args.headless = True
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            print(json.dumps(check(browser, portable=args.portable), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
