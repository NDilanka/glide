"""Follow moving rows without approving anything. Review a reference once."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from .catalog import FILES
from .check import snapshot, wait
from .driver import Session, launch
from .source import SourceSet


def check(browser):
    if not __debug__:
        raise RuntimeError("The highlight check requires assertions.")
    with TemporaryDirectory(prefix="glide-guidance-") as temporary:
        root = Path(temporary)
        inbox, reports = root / "Inbox", root / "Reports"
        inbox.mkdir()
        reports.mkdir()
        session = Session(
            browser, {"Inbox": inbox, "Reports": reports}, documents=True, delay=320
        )
        try:
            _practice(session, root)
        finally:
            session.close()
        source = root / "Do Not Copy.md"
        body = b"Generated label guard."
        source.write_bytes(body)
        session = Session(
            browser, {"Inbox": inbox}, sources=SourceSet([source]), reorder=False
        )
        try:
            _selected(session, source, inbox)
        finally:
            session.close()
        assert snapshot(reports) == {"calendar.txt": FILES["calendar"]}
        assert not list(inbox.iterdir())
        return {
            "synthetic": True,
            "browser_version": browser.version,
            "tracked_rotations": 6,
            "highlight_only": True,
            "typed_correction": True,
            "stale_references_blocked": 9,
            "confirmed_reference": True,
            "reference_consumed": True,
            "folder_checked": True,
            "deliveries_before_approval": 0,
            "verified_files": 1,
            "quoted_original": True,
            "changed_original_blocked": True,
        }


def _submit(session, text):
    page = session.page
    page.fill("#request", text)
    page.press("#request", "Enter")
    session.tick()


def _practice(session, root):
    page = session.page
    errors = []
    page.on("pageerror", lambda *_: errors.append(True))
    page.evaluate("clearInterval(interval)")

    def highlight():
        _submit(session, "Where is Calendar?")
        assert session.highlight and session.highlight[0].key == "calendar"
        assert session.proposal is None and session.pending is None
        assert page.evaluate("""stage==='guided' && !armed && by('save').disabled &&
            document.querySelectorAll('[data-state=guide]').length===1 &&
            document.querySelector('[data-state=guide]').dataset.key==='calendar'""")

    def refused():
        _submit(session, "Save that one")
        assert page.evaluate("!armed && !planning && by('save').disabled")
        assert session.proposal is None and session.highlight is None
        assert session.delivered == 0 and not snapshot(root)

    refused()
    highlight()
    for _ in range(6):
        page.evaluate("rotate()")
        session.tick()
        assert page.evaluate("""()=>{
            const row=rows.querySelector('[data-state=guide]');
            const index=Array.from(rows.children).indexOf(row)+1;
            return row.dataset.key==='calendar' && getComputedStyle(row).borderColor==='rgb(34, 98, 173)' &&
                by('row-location').textContent==='Row '+index+' of 6' && by('save').disabled;
        }""")
        assert not snapshot(root)
    page.keyboard.press("Escape")
    refused()
    highlight()
    page.select_option("#folder", "Reports")
    refused()
    highlight()
    page.evaluate("guided.row.replaceWith(guided.row.cloneNode(true))")
    refused()
    highlight()
    page.evaluate("guided.row.querySelector('b').textContent='Changed'")
    refused()
    page.evaluate("rows.querySelector('[data-key=calendar] b').textContent='Calendar'")
    highlight()
    page.evaluate("rows.append(guided.row.cloneNode(true))")
    refused()
    page.evaluate("rows.lastElementChild.remove()")
    highlight()
    page.evaluate("guided.until=performance.now()-1")
    refused()
    highlight()
    with patch("sim.downloads.driver.monotonic", return_value=session.highlight[2]+1):
        refused()
    highlight()
    page.evaluate("by('folder').selectedOptions[0].text='Changed destination'")
    refused()
    page.evaluate("by('folder').selectedOptions[0].text='Reports'")

    _submit(session, "Show Music, actually Calendar")
    assert session.highlight[0].key == "calendar" and not session.proposal
    _submit(session, "Could you save the highlighted file?")
    assert session.highlight is None and session.proposal.artifact.key == "calendar"
    assert session.proposal.destination == "Reports"
    assert page.evaluate("armed && !by('save').disabled && document.activeElement===by('stop')")
    assert not snapshot(root) and session.delivered == 0
    page.keyboard.press("Escape")
    refused()
    highlight()
    _submit(session, "Download that one.")
    assert session.proposal.artifact.key == "calendar"
    page.click("#save")
    wait(session, lambda: session.saved == 1)
    assert session.delivered == 1
    _submit(session, "Save it")
    assert session.proposal is None and session.highlight is None
    assert snapshot(root) == {"Reports/calendar.txt": FILES["calendar"]}
    assert not errors


def _selected(session, source, inbox):
    page = session.page
    _submit(session, 'Highlight the file named "Do Not Copy".')
    assert page.evaluate("stage==='guided' && by('save').disabled")
    assert session.highlight[0].filename == source.name
    source.write_bytes(b"Edited after location.")
    _submit(session, "Save it")
    assert page.evaluate("!armed && by('save').disabled")
    assert session.proposal is None and session.highlight is None and not list(inbox.iterdir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    args = parser.parse_args()
    args.headless = True
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            print(json.dumps(check(browser), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
