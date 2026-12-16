"""Real generated downloads with Pause, re-review, and late completion."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from native.word_heading import read_back

from .catalog import FILES
from .check import snapshot, wait
from .driver import Session, launch


def check(browser, *, portable=False):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    with TemporaryDirectory(prefix="glide-paused-samples-") as temp:
        root = Path(temp)
        folders = {key: root / key for key in ("Inbox", "Reports")}
        for folder in folders.values():
            folder.mkdir()
        session = Session(
            browser, folders, delay=250, reorder=True, documents=True, portable=portable
        )
        page = session.page
        errors = []
        page.on("pageerror", lambda *_: errors.append(True))
        expected = {}

        def unchanged():
            assert snapshot(root) == expected

        def review(name):
            page.fill("#request", "Save " + name)
            page.click("#prepare")
            session.tick()
            assert page.evaluate(
                "armed && stage==='review' && selected===" + repr(name.lower())
            )
            unchanged()

        def approve():
            page.click("#save")
            session.tick()
            assert page.evaluate("stage==='holding' && !by('pause').hidden")

        def paused():
            assert page.evaluate(
                "stage==='paused' && !armed && by('save').disabled && document.activeElement===by('resume')"
            )
            assert session.pending is None and session.proposal is None
            unchanged()

        def resume(name):
            page.keyboard.press("Enter")
            session.tick()
            assert page.evaluate(
                "stage==='review' && armed && !paused && document.activeElement===by('stop')"
            )
            assert page.inner_text("#work") == "File overview"
            assert page.inner_text("#filename") == name.lower() + ".txt"
            assert "Reports" in page.inner_text("#review")
            assert session.pending is None
            unchanged()

        try:
            page.select_option("#folder", "Reports")
            # Save clicked, but host has not dispatched the blob. Keyboard pause
            # must work before that first poll. Check the control geometry first.
            review("Garden")
            page.click("#save")
            for width, height in ((375, 667), (820, 640), (1100, 820)):
                page.set_viewport_size({"width": width, "height": height})
                assert page.evaluate("""()=>{
                  const p=by('pause').getBoundingClientRect(), s=by('stop').getBoundingClientRect();
                  return p.width>0 && s.width>0 && (p.top>=s.bottom || p.bottom<=s.top || p.right<=s.left || p.left>=s.right);
                }""")
            page.keyboard.press("F8")
            session.tick()
            paused()
            assert session.delivered == 0
            page.keyboard.press("Escape")
            session.tick()
            assert page.is_hidden("#resume")

            # A held press must take effect before release. Releasing over a
            # replacement control may not resume the request.
            review("Music")
            approve()
            wait(session, lambda: session.pending is not None)
            page.locator("#pause").hover()
            page.mouse.down()
            session.tick()
            paused()
            page.mouse.up()
            session.tick()
            paused()
            page.keyboard.press("Escape")
            session.tick()

            # Delay genuine delivery until after Pause and a fresh review of
            # the same source. Releasing the old blob never approves the new one.
            review("Weather")
            page.evaluate("""()=>{
              const click=HTMLAnchorElement.prototype.click;
              HTMLAnchorElement.prototype.click=function(){
                HTMLAnchorElement.prototype.click=click;
                window.deliverOld=()=>click.call(this);
              };
            }""")
            approve()
            page.locator("#pause").hover()
            page.mouse.down()
            session.tick()
            paused()
            page.mouse.up()
            page.evaluate("rotate()")
            resume("Weather")
            page.evaluate("deliverOld()")
            wait(session, lambda: session.discarded == 1)
            unchanged()
            assert page.evaluate("stage==='review' && armed")
            page.evaluate("by('save').click()")
            session.tick()
            unchanged()
            page.click("#save")
            session.tick()
            wait(session, lambda: session.saved == 1)
            expected["Reports/weather.txt"] = FILES["weather"]
            unchanged()

            # The completed resumed save is the reference for a separately
            # reviewed document, even when the CLI chooses its default engine.
            page.fill("#request", "Turn it into a document")
            page.click("#prepare")
            session.tick()
            assert page.is_visible("#document-details") and page.is_hidden("#pause")
            assert page.inner_text("#document-source") == "weather.txt"
            unchanged()
            page.click("#save")
            session.tick()
            assert page.is_hidden("#pause")
            wait(session, lambda: session.writer.published == 1, seconds=30)
            doc = folders["Reports"] / "weather.docx"
            read_back(
                doc,
                "Weather",
                FILES["weather"].decode().splitlines()[-1],
                formatted=True,
            )
            expected["Reports/weather.docx"] = doc.read_bytes()
            unchanged()

            # Pause after the host has read ready and before the final browser
            # claim, with verified source bytes already in host memory.
            review("Calendar")
            approve()
            wait(session, lambda: session.pending is not None)
            page.evaluate("readyAt=performance.now()-1")
            publish = session._publish

            def intervene():
                page.keyboard.press("F8")
                publish()

            with patch.object(session, "_publish", side_effect=intervene):
                session.tick()
            session.tick()
            paused()
            page.locator("#stop").click()
            session.tick()
            assert page.is_hidden("#resume")
            unchanged()

            for change in ("replace", "rename", "duplicate", "focus", "folder", "edit"):
                review("Travel")
                approve()
                # The focused button also supports ordinary keyboard/switch activation.
                assert page.evaluate("document.activeElement===by('pause')")
                page.keyboard.press("Space")
                session.tick()
                paused()
                if change in {"replace", "rename", "duplicate"}:
                    page.evaluate("window.before=rows.innerHTML")
                    page.evaluate(
                        {
                            "replace": "paused.row.replaceWith(paused.row.cloneNode(true))",
                            "rename": "paused.row.querySelector('b').textContent='Other'",
                            "duplicate": "rows.append(paused.row.cloneNode(true))",
                        }[change]
                    )
                elif change == "focus":
                    page.evaluate("window.dispatchEvent(new Event('blur'))")
                elif change == "folder":
                    page.select_option("#folder", "Inbox")
                else:
                    page.fill("#request", "Save Music")
                session.tick()
                assert page.is_hidden("#resume") and page.evaluate(
                    "stage==='idle' && !paused"
                )
                if change in {"replace", "rename", "duplicate"}:
                    page.evaluate("rows.innerHTML=before")
                page.select_option("#folder", "Reports")
                unchanged()
            assert not errors
            return {
                "synthetic": True,
                "browser_version": browser.version,
                "saved": session.saved,
                "delayed_blob_dropped": True,
                "document_after_resumed_save": True,
                "portable_docx": session.writer.portable,
                "pause_and_stop_distinct_layouts": 3,
                "pause_before_dispatch": True,
                "pause_before_final_claim": True,
                "fresh_keyboard_review": True,
                "invalidations": 6,
                "correct_contents": True,
            }
        finally:
            session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--portable", action="store_true")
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
