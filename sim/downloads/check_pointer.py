"""Exercise opt-in mouse cancellation at the boundaries of real practice downloads."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from .catalog import FILES
from .check import wait
from .driver import Session, launch


def check(browser):
    if not __debug__:
        raise RuntimeError("Run the pointer checks with assertions enabled.")
    with TemporaryDirectory(prefix="glide-pointer-") as tmp:
        root = Path(tmp)
        session = Session(browser, {"Inbox": root}, delay=300, reorder=True)
        page = session.page
        option = page.get_by_role(
            "checkbox", name="Cancel a pending save when I move the mouse on this page"
        )
        expected = {}

        def files_match():
            return {path.name: path.read_bytes() for path in root.iterdir()} == expected

        def review(name):
            page.fill("#request", "Save " + name)
            page.click("#prepare")
            session.tick()
            assert page.evaluate("armed && stage==='review'")
            assert files_match()

        def approve():
            page.click("#save")
            assert page.evaluate("stage==='pending'")
            session.tick()
            assert page.evaluate("stage==='holding'")

        def assert_takeover():
            assert page.evaluate("stage==='idle' && by('save').disabled")
            assert page.inner_text("#review") == "Mouse moved. Save cancelled."

        def keyboard_approve():
            page.mouse.move(40, 40)
            assert page.evaluate("document.activeElement.id==='stop'")
            page.keyboard.press("Shift+Tab")
            assert page.evaluate("document.activeElement.id==='save'")
            page.keyboard.press("Space")
            session.tick()
            assert page.evaluate("stage==='holding'")

        def saved(name):
            wait(session, lambda: page.evaluate("stage==='complete'"))
            expected[name + ".txt"] = FILES[name]
            assert files_match()

        try:
            assert not option.is_checked()
            review("Weather")
            approve()
            page.locator("#available").hover()
            saved("weather")

            # Enabling the option on a live review preserves the approval
            # button. Moving to it, including after pointerdown, is allowed.
            review("Music")
            option.check()
            page.locator("#rows").hover()
            page.locator("#save").hover(position={"x": 12, "y": 12})
            page.mouse.down()
            page.locator("#save").hover(position={"x": 14, "y": 12})
            assert page.evaluate("stage==='review' && armed")
            page.mouse.up()
            assert page.evaluate("stage==='pending'")
            delivered = session.delivered
            page.locator("#save").hover(position={"x": 16, "y": 12}, force=True)
            assert_takeover()
            session.tick()
            assert (
                session.delivered == delivered
                and session.proposal is None
                and files_match()
            )

            # Release a legitimate old browser delivery after its grace
            # period and after takeover, while the replacement is in review.
            review("Travel")
            page.evaluate("""()=>{
              const click=HTMLAnchorElement.prototype.click;
              HTMLAnchorElement.prototype.click=function(){
                HTMLAnchorElement.prototype.click=click;
                window.deliver=()=>click.call(this);
              };
            }""")
            approve()
            assert "Move the mouse" in page.inner_text("#review")
            page.wait_for_timeout(session.delay + 20)
            session.tick()
            assert session.pending is None and page.evaluate("stage==='holding'")
            page.locator("#available").hover()
            assert_takeover()
            review("Library")
            discarded = session.discarded
            page.evaluate("deliver()")
            wait(session, lambda: session.discarded == discarded + 1)
            assert page.evaluate("armed && stage==='review'") and files_match()

            # Waiting with a stationary pointer must allow a keyboard save.
            # An untrusted script event cannot take over for the user.
            keyboard_approve()
            page.mouse.move(40, 40)
            page.evaluate(
                "dispatchEvent(new PointerEvent('pointermove',{pointerType:'mouse',movementX:8}))"
            )
            saved("library")

            # Inject movement after the host polled 'ready' with the real
            # payload in memory, immediately before the browser's final claim.
            review("Music")
            keyboard_approve()
            publish = session._publish

            def before_claim():
                assert session.pending is not None and page.evaluate(
                    "stage==='holding'"
                )
                page.mouse.move(41, 40)
                assert_takeover()
                publish()

            with patch.object(session, "_publish", before_claim):
                wait(session, lambda: page.evaluate("stage==='idle'"))
            assert session.proposal is None and files_match()

            # Once claim has disabled the controls the save is committed
            # from the user's perspective, even before the disk write.
            review("Travel")
            approve()
            deliver = session.supervisor.publish

            def after_claim(*args):
                assert page.evaluate("stage==='committing' && by('takeover').disabled")
                page.locator("#available").hover()
                assert page.evaluate("stage==='committing'")
                return deliver(*args)

            with patch.object(session.supervisor, "publish", after_claim):
                saved("travel")
            assert page.inner_text("#review") == "Saved and verified."

            # Editing the preference by keyboard on a fresh review also
            # leaves that target intact. Focus loss still cancels a transfer.
            review("Music")
            option.focus()
            page.keyboard.press("Space")
            assert not option.is_checked() and page.evaluate("armed")
            page.keyboard.press("Space")
            assert option.is_checked() and page.evaluate("armed")
            approve()
            page.evaluate("dispatchEvent(new Event('blur'))")
            session.tick()
            assert page.evaluate("stage==='idle'") and files_match()
            return {
                "synthetic": True,
                "browser_version": browser.version,
                "default_off": True,
                "moving_to_save_allowed": True,
                "movement_before_dispatch_cancelled": True,
                "delayed_delivery_discarded": True,
                "movement_immediately_before_claim_cancelled": True,
                "movement_after_claim_kept_receipt": True,
                "stationary_keyboard_save_completed": True,
                "one_css_pixel_cancelled": True,
                "movement_with_option_off_completed": True,
                "focus_loss_cancelled": True,
                "browser_downloads": session.delivered,
                "files_published": session.saved,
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
