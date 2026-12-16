"""Copy selected, generated originals in a real browser without exposing their contents."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from .check import snapshot, wait
from .driver import Session, launch
from .source import SourceSet


def _long_label(browser, root, output):
    from duplex.steering import Steering

    path = root / ("x" * (Steering.MAX_LABEL_CHARACTERS + 1) + ".md")
    path.write_bytes(b"Generated long label check.")
    sources = SourceSet([root / "Field-notes.md", path])
    # Supplying models here would normally enable the microphone UI. A
    # partially supported vocabulary must instead leave every row selectable.
    session = Session(
        browser, {"Reports": output}, sources=sources, reorder=False, models=(None, None)
    )
    try:
        page = session.page
        assert session.voice is None and not page.is_visible("#speak")
        assert "too long" in page.inner_text("#voice-help")
        assert page.evaluate("!window.voice")
        assert page.locator(".pick").count() == 2
        for width in (1100, 375):
            page.set_viewport_size({"width": width, "height": 760})
            page.get_by_role("button", name="Review " + path.name, exact=True).click()
            session.tick()
            assert page.inner_text("#filename") == path.name
            assert page.evaluate("armed && document.documentElement.scrollWidth<=innerWidth")
            page.keyboard.press("Escape")
            session.tick()
        assert not session.saved and not session.delivered
    finally:
        session.close()
        path.unlink()


def check(browser):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    with TemporaryDirectory(prefix="glide-selected-") as folder:
        root = Path(folder)
        chosen = root / "Originals"
        output = root / "Reports"
        chosen.mkdir()
        output.mkdir()
        fixture = {
            "Field-notes.md": "# Field notes\n\nTrip 4821. Café open until 6.\n".encode(),
            "Trip_log.txt": b"Window closes at 14:37.\r\n",
            "Budget.txt": b"Disposable budget fixture.",
            "Forecast.txt": b"Test forecast for Monday.",
            "Do Not Distribute.txt": b"Generated local-only label test.",
        }
        for name, body in fixture.items():
            (chosen / name).write_bytes(body)
        (chosen / "Unselected.txt").write_bytes(b"Out of scope")
        (output / "Budget.txt").write_bytes(b"Keep the old result.")
        originals = SourceSet([chosen / name for name in fixture])
        _long_label(browser, chosen, output)
        session = Session(
            browser,
            {"Reports": output},
            sources=originals,
            documents=True,
            reorder=False,
            temporary=False,
            delay=350,
        )
        try:
            _exercise(session, chosen, output, fixture)
            return {
                "synthetic": True,
                "browser_version": browser.version,
                "selected_files": len(originals.rows),
                "saved": session.saved,
                "browser_downloads": session.delivered,
                "host_only_content": True,
                "unselected_refused": True,
                "changed_before_approval_refused": True,
                "changed_after_approval_refused": True,
                "existing_copy_preserved": True,
                "changed_review_refused": True,
                "pause_revoked": True,
                "separate_approval": True,
                "typed_correction": True,
                "row_review": True,
                "long_label_fallback": True,
                "held_review_aborted": True,
                "full_destination_checked": True,
                "paused_row_requires_approval": True,
                "utf8_preserved": True,
                "originals_intact": True,
            }
        finally:
            session.close()


def _exercise(session, chosen, output, fixture):
    page = session.page
    errors = []
    page.on("pageerror", lambda *_: errors.append(True))
    assert session.writer is None and not page.is_visible("#speak")
    assert page.inner_text("#available") == "Selected files"
    assert page.locator("#rows .row").count() == len(fixture)
    assert "Unselected" not in page.inner_text("#rows")
    before = snapshot(output)
    assert before == {"Budget.txt": b"Keep the old result."}

    def review(text, filename=None):
        page.fill("#request", text)
        page.click("#prepare")
        session.tick()
        if filename:
            assert page.evaluate("stage==='review' && armed")
            assert page.inner_text("#filename") == filename
        else:
            assert page.evaluate("stage==='idle' && !armed && by('save').disabled")
        assert snapshot(output) == before

    def approve():
        page.click("#save")
        session.tick()

    def refused():
        wait(session, lambda: page.evaluate("stage==='idle'"))
        assert session.pending is None and session.saved == 0
        assert snapshot(output) == before

    # Inspect all host → browser evaluation arguments after setup. No source
    # text should be passed, even during a successful copy.
    evaluate = page.evaluate

    def metadata_only(code, arg=None):
        encoded = str(arg)
        assert all(body.decode().strip() not in encoded for body in fixture.values())
        return evaluate(code, arg)

    with patch.object(page, "evaluate", side_effect=metadata_only):
        review("Save Unselected")
        review("Email the budget")
        review("Save Forecast", "Forecast.txt")
        (chosen / "Forecast.txt").write_bytes(b"Changed before approval")
        approve()
        refused()
        review("Save Forecast")

        review("Save Trip log", "Trip_log.txt")
        approve()
        assert session.pending is not None
        (chosen / "Trip_log.txt").write_bytes(b"Changed after approval")
        refused()

        review("Save Budget", "Budget.txt")
        approve()
        refused()

        review("Save Field notes", "Field-notes.md")
        page.evaluate("by('filename').textContent='Other.txt'")
        approve()
        refused()

        review("Save Budget, actually Field notes", "Field-notes.md")
        page.evaluate("rotate()")
        approve()
        assert session.pending and session.delivered == 0
        page.keyboard.press("F8")
        session.tick()
        assert session.pending is None and page.is_visible("#resume")
        page.wait_for_timeout(session.delay + 50)
        session.tick()
        assert snapshot(output) == before
        page.click("#resume")
        session.tick()
        assert page.inner_text("#filename") == "Field-notes.md"
        assert snapshot(output) == before
        approve()
        wait(session, lambda: session.saved == 1)
        assert not page.is_visible("#make-document")
        assert snapshot(output) == {
            **before,
            "Field-notes.md": fixture["Field-notes.md"],
        }
        assert session.delivered == 0 and not errors
        before = snapshot(output)
        review("Save Do Not Distribute")
        button = page.get_by_role("button", name="Review Do Not Distribute.txt", exact=True)
        # Neither a script's click nor releasing a held pointer after Escape
        # may create a new review for the previously pressed name.
        button.evaluate("el=>el.click()")
        session.tick()
        assert page.evaluate("!armed && !planning")
        button.hover()
        page.mouse.down()
        page.keyboard.press("Escape")
        page.mouse.up()
        session.tick()
        assert page.evaluate("!armed && !planning && by('save').disabled")
        # If the row was replaced between the gesture and the host poll,
        # do not revive the review even with visually identical metadata.
        button.click()
        button.evaluate("""el=>{
          window.originalRow=el.parentElement;
          window.replacement=originalRow.cloneNode(true);
          originalRow.replaceWith(replacement);
        }""")
        session.tick()
        assert page.evaluate("!armed && by('save').disabled")
        page.evaluate("window.replacement.replaceWith(window.originalRow)")
        button.click()
        session.tick()
        assert page.inner_text("#filename") == "Do Not Distribute.txt"
        assert page.inner_text("#copy-destination") == "To " + str(output)
        assert page.evaluate("document.activeElement===by('stop')")
        page.evaluate("by('copy-destination').textContent='To a different folder'")
        approve()
        assert not session.pending and snapshot(output) == before
        page.set_viewport_size({"width": 375, "height": 760})
        button.focus()
        button.press("Enter")
        session.tick()
        assert page.evaluate("armed && document.documentElement.scrollWidth<=innerWidth")
        assert snapshot(output) == before
        approve()
        assert session.pending
        page.keyboard.press("F8")
        session.tick()
        assert session.pending is None and page.is_visible("#resume")
        page.click("#resume")
        session.tick()
        assert page.inner_text("#filename") == "Do Not Distribute.txt"
        assert page.evaluate("armed && document.activeElement===by('stop')")
        assert snapshot(output) == before
        approve()
        wait(session, lambda: session.saved == 2)
        assert snapshot(output) == {
            **before,
            "Do Not Distribute.txt": fixture["Do Not Distribute.txt"],
        }
        assert session.delivered == 0 and not errors
        assert all(
            body.decode().strip() not in page.content() for body in fixture.values()
        )
        assert snapshot(chosen) == {
            **fixture,
            "Forecast.txt": b"Changed before approval",
            "Trip_log.txt": b"Changed after approval",
            "Unselected.txt": b"Out of scope",
        }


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
