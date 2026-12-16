"""Real, isolated browser downloads under correction, reordering and Stop."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from playwright.sync_api import sync_playwright

from .driver import Session, launch


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


def wait(session, predicate, seconds=8):
    until = monotonic() + seconds
    while not predicate():
        if monotonic() >= until:
            raise AssertionError("The download did not reach its expected state.")
        session.page.wait_for_timeout(15)
        session.tick()


def check(browser):
    """Exercise the normal driver. The test clock only shortens the undo window."""
    if not __debug__:
        raise RuntimeError("This check requires Python assertions.")
    with TemporaryDirectory(prefix="glide-replace-") as temp:
        root = Path(temp)
        locations = {s: root / s for s in ("Inbox", "Reports")}
        for folder in locations.values():
            folder.mkdir()
            (folder / "existing.txt").write_bytes(b"independent sentinel")
        (locations["Inbox"] / "garden.txt").write_bytes(b"retain earlier revision")
        expected = snapshot(root)
        session = Session(browser, locations, delay=375, reorder=True)
        page = session.page
        errors = []
        page.on("pageerror", lambda _: errors.append(True))

        def review(text, target=None, folder="Inbox"):
            page.select_option("#folder", folder)
            page.fill("#request", text)
            page.click("#prepare")
            session.tick()
            assert snapshot(root) == expected
            if target:
                assert page.evaluate(
                    "armed && !by('save').disabled && stage==='review'"
                )
                assert page.evaluate("selected") == target
                assert (
                    page.locator("[data-state=review] b").inner_text() == target.title()
                )
                assert page.evaluate("by('filename').textContent") == target + ".txt"
            else:
                assert page.evaluate("!armed && by('save').disabled")

        def approve():
            page.click("#save")
            session.tick()
            assert page.evaluate("stage==='holding' && by('save').disabled")
            assert snapshot(root) == expected

        def release():
            page.evaluate("releaseOld()")
            before = session.discarded
            wait(session, lambda: session.discarded == before + 1)
            assert snapshot(root) == expected

        def hold():
            # Deliberately start the older, real blob download after a new request.
            # The host still sees a normal Playwright Download and its real bytes.
            page.evaluate("""()=>{
              const original=HTMLAnchorElement.prototype.click;
              HTMLAnchorElement.prototype.click=function(){
                const a=this;
                HTMLAnchorElement.prototype.click=original;
                window.releaseOld=()=>original.call(a);
              };
            }""")

        try:
            for text in (
                "download whatever",
                "save Weather and Travel",
                "do not save Garden",
                "Save Music and email it",
                "save Unknown, actually Garden",
            ):
                review(text)
            assert session.delivered == 0
            # A held press started on an earlier proposal must not count as
            # fresh approval when its replacement appears at the same spot.
            review("Save Weather", "weather")
            page.locator("#save").hover()
            page.mouse.down()
            page.keyboard.press("Escape")
            page.locator("#request").focus()
            page.keyboard.press("Control+a")
            page.keyboard.type("Save Music")
            page.keyboard.press("Enter")
            session.tick()
            assert page.evaluate("armed && selected==='music'")
            page.mouse.up()
            session.tick()
            assert page.evaluate("stage==='review' && !by('save').disabled")
            assert session.delivered == 0 and snapshot(root) == expected
            # Stop after pressing Save but before the host reads the command.
            page.click("#save")
            assert page.evaluate("stage==='pending'")
            page.locator("#stop").hover()
            page.mouse.down()
            session.tick()
            assert page.evaluate("stage==='idle'") and session.delivered == 0
            page.mouse.up()
            review("Could you save the Music report?", "music")
            page.evaluate("by('save').click()")
            session.tick()
            assert page.evaluate("armed") and session.delivered == 0
            # Wait for the real timer and prove a changed index with the same file.
            index = page.evaluate("Array.from(rows.children).indexOf(reviewedRow)")
            wait(
                session,
                lambda: (
                    page.evaluate("Array.from(rows.children).indexOf(reviewedRow)")
                    != index
                ),
            )
            assert page.evaluate("armed && reviewedRow.dataset.key==='music'")
            hold()
            approve()
            # Replacement also selects a different destination. No approval is inherited.
            review("Save Music, actually Weather", "weather", "Reports")
            release()
            assert page.evaluate("armed && selected==='weather'")
            page.evaluate("rotate()")
            assert page.evaluate("document.activeElement===by('stop')")
            page.keyboard.press("Shift+Tab")
            assert page.evaluate("document.activeElement===by('save')")
            page.keyboard.press("Enter")
            session.tick()
            assert page.evaluate("stage==='holding' && by('save').disabled")
            assert snapshot(root) == expected
            wait(session, lambda: session.saved == 1)
            expected["Reports/weather.txt"] = (
                b"Weather\n\nClear mornings through Friday. Rain after 18:00 on Saturday.\n"
            )
            assert snapshot(root) == expected and page.evaluate("stage==='complete'")
            assert session.delivered == 2 and session.discarded == 1

            # Identical filename and bytes still cannot reuse a previous approval.
            review("Save Calendar", "calendar")
            hold()
            approve()
            review("Save Calendar", "calendar", "Reports")
            release()
            assert page.evaluate("armed && selected==='calendar'")
            page.keyboard.press("Escape")
            session.tick()
            assert not page.evaluate("armed") and snapshot(root) == expected

            # Stop at the last user-visible point with the payload already received.
            for event in (
                "Stop",
                "Escape",
                "edit",
                "destination",
                "focus",
                "hold_stop",
                "hold_save",
                "hold_space",
            ):
                review("Travel", "travel")
                approve()
                wait(session, lambda: session.pending is not None)
                if event == "Stop":
                    page.click("#stop")
                elif event == "Escape":
                    page.keyboard.press("Escape")
                elif event == "edit":
                    page.fill("#request", "Save Library")
                elif event == "destination":
                    page.select_option("#folder", "Reports")
                elif event == "hold_space":
                    page.locator("#stop").focus()
                    page.keyboard.down("Space")
                elif event.startswith("hold_"):
                    page.locator("#" + event[5:]).hover()
                    page.mouse.down()
                else:
                    page.evaluate("window.dispatchEvent(new Event('blur'))")
                session.tick()
                page.wait_for_timeout(session.delay + 20)
                session.tick()
                assert page.evaluate("stage==='idle' && by('save').disabled")
                assert session.pending is None and snapshot(root) == expected
                if event == "hold_space":
                    page.keyboard.up("Space")
                elif event.startswith("hold_"):
                    page.mouse.up()

            # Lose, duplicate, replace or alter the selected row during review.
            for change in (
                "reviewedRow.remove()",
                "rows.append(reviewedRow.cloneNode(true))",
                "reviewedRow.replaceWith(reviewedRow.cloneNode(true))",
                "reviewedRow.hidden=true;reviewedRow.hidden=false",
                "reviewedRow.querySelector('b').textContent='Changed'",
                "reviewedRow.dataset.file='music.txt'",
            ):
                review("Save Travel", "travel")
                page.evaluate("window.originalRows=rows.innerHTML")
                page.evaluate(change)
                session.tick()
                assert page.evaluate("stage==='idle' && by('save').disabled")
                page.evaluate("rows.innerHTML=originalRows")
                assert snapshot(root) == expected

            review("Save Library", "library")
            page.evaluate("expires=performance.now()-1")
            session.tick()
            assert page.evaluate("stage==='idle' && by('save').disabled")
            review("Save Garden", "garden")
            approve()
            wait(session, lambda: session.proposal is None)
            observed = snapshot(root)
            assert page.evaluate("stage==='idle'") and observed == expected
            assert (
                session.saved == 1
                and session.delivered == 12
                and session.discarded == 2
            )
            assert not errors
            return {
                "synthetic": True,
                "browser_version": browser.version,
                "actual_browser_downloads": session.delivered,
                "files_published": session.saved,
                "payload_sha256": hashlib.sha256(
                    observed["Reports/weather.txt"]
                ).hexdigest(),
                "delayed_dropped": session.discarded,
                "independent_bytes_checked": True,
                "correct_destination_only": True,
                "sentinels_intact": True,
                "untrusted_approval_refused": True,
                "live_reorder": True,
                "abstentions": 5,
                "cancellations_after_delivery": 8,
                "stale_save_press_blocked": True,
                "held_stop_prevented_dispatch": True,
                "keyboard_save": True,
                "invalidated_selections": 6,
                "expiry_refused": True,
                "same_name_replacement": True,
                "existing_file_preserved": True,
            }
        finally:
            session.close()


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
