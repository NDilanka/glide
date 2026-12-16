"""Exercise typed replacement of an interrupted or missed local button request."""

import argparse
import json
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from duplex.stream_types import Update

from .driver import HERE, Session, launch
from .voice_check import _SYNTH, _opened


class _DelayedResult:
    """Wait inside the real steering worker until the test releases its response."""

    def __init__(self, target):
        self.target = target
        self.received = Event()
        self.release = Event()
        self.closed = Event()
        self.events = []

    def scene(self, scene):
        self.revision = scene.revision

    def audio(self, pcm):
        if self.received.is_set():
            return
        self.received.set()
        if not self.release.wait(8):
            raise RuntimeError("Timed out waiting for the replacement review.")
        if self.target:
            self.events.append(Update("final", self.target, self.revision))
        self.events.append(Update("end", revision=self.revision))

    def poll(self):
        events, self.events = self.events, []
        return events

    def interrupt(self):
        pass

    def close(self):
        self.closed.set()


def check(browser):
    if not __debug__:
        raise RuntimeError("Run the browser checks with assertions enabled.")
    session = Session(
        browser,
        (HERE / "desk.html").read_bytes(),
        "Practice journal",
        voice_models=(None, None),
    )
    page = session.page
    late = _DelayedResult("Menu")
    missed = _DelayedResult(None)
    missed.release.set()

    def pump(until):
        deadline = monotonic() + 8
        while not until():
            if monotonic() > deadline:
                raise AssertionError("Expected review state did not arrive.")
            session.tick()
            page.wait_for_timeout(15)

    def submit(request):
        page.fill("#request", request)
        page.click("#prepare")
        session.tick()

    def refused():
        return page.evaluate(
            "!planning && !armed && by('run').disabled && by('outline').hidden"
        )

    def toolbar_review():
        assert session.voice.name == "Toolbar"
        assert page.evaluate(
            "armed && !by('run').disabled && document.activeElement.id==='stop'"
        )
        button = page.frame_locator("iframe").locator("#toolbar").bounding_box()
        outline = page.locator("#outline").bounding_box()
        assert (
            button and outline and all(abs(button[k] - outline[k]) < 1 for k in button)
        )

    try:
        page.evaluate(_SYNTH)
        session.eval_app("""(()=>{
          globalThis.clicks=[];document.addEventListener('click',e=>clicks.push(e.target.id),true);
          const nav=document.querySelector('nav');
          for (const [label,hidden] of [['Map',false],['Map',false],['Archive',true]]){
            const b=document.createElement('button');b.textContent=label;b.hidden=hidden;nav.append(b);
          }
        })()""")
        session.planner = Mock()
        session.planner.plan.side_effect = AssertionError(
            "A locator reached the action planner."
        )
        with patch.object(session.voice.stream, "_factory", side_effect=[late, missed]):
            page.click("#speak")
            pump(late.received.is_set)
            assert page.evaluate("tracks.length===1 && tracks[0].readyState==='live'")
            # The user can start typing while the previous decode is in flight.
            request = "Show the menu, actually the toolbar"
            page.locator("#request").focus()
            assert page.evaluate("tracks[0].readyState==='live'")
            # A text insertion (including an input method) can arrive with
            # neither a pointer press nor a preceding keydown in the field.
            page.keyboard.insert_text("Show")
            assert page.evaluate("tracks[0].readyState==='ended'")
            page.keyboard.type(request.removeprefix("Show"))
            assert page.evaluate("tracks.every(t=>t.readyState==='ended') && !armed")
            page.click("#prepare")
            session.tick()
            toolbar_review()
            late.release.set()
            pump(late.closed.is_set)
            session.tick()
            toolbar_review()
            assert (
                page.input_value("#request") == request
                and session.eval_app("clicks") == []
            )

            page.keyboard.press("Escape")
            page.click("#speak")
            pump(
                lambda: page.evaluate(
                    "!planning && by('review').textContent.includes('Choose from list')"
                )
            )
            assert refused() and page.input_value("#request") == ""
            submit("Could you show me where the Toolbar is?")
            toolbar_review()
            session.eval_app(
                "document.querySelector('#toolbar').style.marginLeft='4px'"
            )
            page.click("#run")
            session.tick()
            assert refused() and session.eval_app("clicks") == []

        for request in (
            "Show Map",
            "Show Archive",
            "Find Map, actually Toolbar",
            "She asked me to show Toolbar",
            "Don't show Toolbar",
            "Show either Menu or Toolbar",
            "Circle Menu",
            "Clear the overlay",
            "Write a note saying Toolbar",
        ):
            submit(request)
            assert refused() and session.eval_app("clicks") == []
        session.planner.plan.assert_not_called()
        submit("Show the menu, actually the toolbar")
        toolbar_review()
        page.keyboard.press("Shift+Tab")
        assert page.evaluate("document.activeElement===by('run')")
        page.keyboard.press("Enter")
        session.tick()
        assert _opened(session) and session.eval_app("clicks") == ["toolbar"]
        submit('Click "Menu"')
        assert page.evaluate("armed && by('outline').hidden")
        page.click("#run")
        session.tick()
        assert session.eval_app("clicks") == ["toolbar", "menu"]
        session.planner.plan.assert_not_called()
        assert page.evaluate(
            "tracks.length===2 && tracks.every(t=>t.readyState==='ended')"
        )
        return {
            "synthetic": True,
            "browser_version": browser.version,
            "microphone_off_on_edit": True,
            "late_result_discarded": True,
            "miss_recovered": True,
            "no_transcript_transfer": True,
            "aligned_outline": True,
            "stale_review_blocked": True,
            "refusals": 9,
            "keyboard_approval": True,
            "quoted_command_preserved": True,
            "planner_calls_for_locators": 0,
            "clicks_before_approval": 0,
            "approved_clicks": 2,
        }
    finally:
        late.release.set()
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
