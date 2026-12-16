"""Exercise offline button selection and review cancellation with generated controls."""

import argparse
import json
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from duplex.stream_types import Update

from .compare_voice import _LAYOUT
from .driver import Session, launch
from .voice_check import _practice_layout

_APP = b"""<!doctype html><title>Practice controls</title>
<button id="menu" aria-pressed="false">Menu</button>
<button id="toolbar" aria-pressed="false">Toolbar</button>
<button>Map</button><button disabled>Map</button><button hidden>Hidden</button>
<script>
for(const button of document.querySelectorAll('[aria-pressed]')){
  button.onclick=()=>{
    button.setAttribute('aria-pressed',String(button.getAttribute('aria-pressed')!=='true'));
  };
}
</script>"""


def _tab_to(page, control):
    for _ in range(20):
        if page.evaluate("id=>document.activeElement.id===id", control):
            return
        page.keyboard.press("Tab")
    raise AssertionError("Control was not reachable by keyboard.")


def check(browser):
    if not __debug__:
        raise RuntimeError("Run the browser checks with assertions enabled.")
    # The scripted recognizer misses one request. No decoder or audio device
    # is needed to exercise recovery, the real browser controls or Run.
    session = Session(browser, _APP, "Practice controls", voice_models=(None, None))
    page = session.page
    try:
        page.evaluate("""()=>{
          window.micCalls=0;
          navigator.mediaDevices.getUserMedia=async()=>{micCalls++;throw Error('No test microphone')};
        }""")
        session.eval_app(
            "globalThis.activations=[]; document.addEventListener('click',e=>activations.push(e.target.id),true)"
        )
        frame = page.frame_locator("iframe")

        def closed():
            return page.evaluate(
                "!by('choices').open && !armed && by('run').disabled && by('outline').hidden"
            )

        def open_list():
            page.get_by_role("button", name="Choose from list").click()
            session.tick()
            assert page.get_by_role(
                "dialog", name="Choose a button to review"
            ).is_visible()
            assert page.evaluate(
                "document.activeElement===by('choice-stop') && !armed && by('run').disabled"
            )
            assert page.locator("#choice-list button").all_text_contents() == [
                "Menu",
                "Toolbar",
            ]

        def choose(label):
            page.get_by_role("dialog").get_by_role(
                "button", name="Review " + label, exact=True
            ).click()
            session.tick()

        def aligned(control):
            button = frame.locator("#" + control).bounding_box()
            outline = page.locator("#outline").bounding_box()
            return (
                button
                and outline
                and all(abs(button[k] - outline[k]) < 1 for k in button)
            )

        with patch.object(session.voice, "stream") as stream:
            page.click("#speak")
            revision = page.evaluate("generation")
            stream.poll.return_value = [Update("end", revision=revision)]
            session.tick()
            assert "Choose from list" in page.locator("#review").inner_text()
            assert closed()
        open_list()
        page.keyboard.press("Escape")
        session.tick()
        assert closed()
        open_list()
        page.evaluate("dispatchEvent(new Event('blur'))")
        session.tick()
        assert closed()
        open_list()
        box = page.locator("#stop").bounding_box()
        page.mouse.click(box["x"] + 3, box["y"] + 3)
        session.tick()
        assert closed()
        open_list()
        session.eval_app(
            "document.querySelector('#menu').setAttribute('title','Updated')"
        )
        choose("Toolbar")
        assert closed()
        open_list()
        choose("Menu")
        assert aligned("menu") and page.evaluate(
            "armed && document.activeElement.id==='stop'"
        )
        run = page.locator("#run").bounding_box()
        page.mouse.move(run["x"] + 5, run["y"] + 5)
        page.mouse.down()
        page.keyboard.press("Escape")
        _tab_to(page, "choose")
        page.keyboard.press("Enter")
        session.tick()
        assert page.evaluate("document.activeElement===by('choice-stop')")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        session.tick()
        assert aligned("toolbar") and page.evaluate("armed")
        page.mouse.up()
        session.tick()
        assert page.evaluate("armed && !by('run').disabled")
        assert session.eval_app("activations") == []

        page.click("#run")
        assert page.evaluate("task==='run'")
        box = page.locator("#stop").bounding_box()
        page.mouse.move(box["x"] + 5, box["y"] + 5)
        page.mouse.down()
        session.tick()
        assert closed() and session.eval_app("activations") == []
        page.mouse.up()

        open_list()
        choose("Toolbar")
        session.eval_app("document.querySelector('#toolbar').style.marginLeft='6px'")
        page.click("#run")
        session.tick()
        assert closed() and session.eval_app("activations") == []

        open_list()
        choose("Toolbar")
        assert aligned("toolbar")
        page.keyboard.press("Shift+Tab")
        assert page.evaluate("document.activeElement===by('run')")
        page.keyboard.press("Enter")
        session.tick()
        assert session.eval_app("activations") == ["toolbar"]
        assert page.evaluate("micCalls===0 && by('request').value===''")
        _practice_layout(page)
        assert page.locator("#choose").is_hidden()
        page.evaluate("by('choose').hidden=false")
        page.evaluate(_LAYOUT, ["Practice", 1])
        assert page.locator("#choose").is_hidden()
        return {
            "synthetic": True,
            "browser_version": browser.version,
            "miss_recovered": True,
            "no_microphone": True,
            "unique_visible_choices": True,
            "separate_run": True,
            "aligned_outline": True,
            "stale_press_blocked": True,
            "held_stop_blocked": True,
            "changed_app_blocked": True,
            "diagnostic_controls_hidden": True,
            "app_clicks": 1,
        }
    finally:
        session.context.close()
        session.voice.stream.wait_closed()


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
