"""Check paired speech agreement and Stop in a headless offline practice journal."""

import argparse
import json
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from duplex.paired_review import PairedVerifier
from duplex.review_stream import ReviewStream

from .driver import HERE, Session, launch
from .voice_check import _SYNTH, _opened


class _ScriptedTurn(ReviewStream):
    """Submit fixed decoder readings on the first generated worklet packet."""

    def __init__(self, scene, free, primary, alternate):
        self.scene_words = scene
        self.free_words = free
        self.decoding = Event()
        self.release = Event()

        def transcribe(pcm):
            self.decoding.set()
            if not self.release.wait(8):
                raise TimeoutError("Timed out waiting to release the second reading.")
            return alternate

        verifier = PairedVerifier(
            Mock(verify=Mock(return_value=primary)), Mock(transcribe=transcribe)
        )
        super().__init__(None, verifier, consent=True)

    def _load_readers(self):
        """The generated readings replace the acoustic models."""

    def audio(self, pcm):
        if self._job is None:
            self._speech_frames.append(pcm)
            self._complete(self.scene_words, self.free_words, None)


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
    menu = "show the menu"
    correction = "show the menu sorry show the toolbar"
    disputed = _ScriptedTurn(menu, menu, (menu, "Menu"), menu + " actually the archive")
    # Both full decoders agree on the corrected request. The live readers
    # contain a garbled opening, exercising recovery in the paired policy.
    corrected = (
        "please the menu sorry show the toolbar",
        "the men you sorry what about the toolbar",
        (correction, ""),
        correction,
    )
    late, success = _ScriptedTurn(*corrected), _ScriptedTurn(*corrected)
    muted = "tracks.every(t => t.readyState === 'ended')"
    refused = "!armed && !planning && by('run').disabled && by('outline').hidden"

    def pump(until):
        deadline = monotonic() + 8
        while not until():
            if monotonic() >= deadline:
                raise AssertionError("Expected journal state did not arrive.")
            session.tick()
            page.wait_for_timeout(15)

    def start(turn):
        page.click("#speak")
        pump(turn.decoding.is_set)
        assert page.evaluate(
            "!armed && by('run').disabled && tracks.at(-1).readyState==='live'"
        )

    try:
        page.evaluate(_SYNTH)
        session.eval_app(
            "window.clicks=0; document.addEventListener('click',()=>clicks++,true)"
        )
        with patch.object(
            session.voice.stream, "_factory", side_effect=[disputed, late, success]
        ):
            start(disputed)
            disputed.release.set()
            pump(lambda: page.evaluate("!planning"))
            assert "end" in session.voice.observed
            assert "final" not in session.voice.observed
            assert page.evaluate(refused) and page.evaluate(muted)

            start(late)
            page.click("#stop")
            session.tick()
            assert page.evaluate(refused) and page.evaluate(muted)
            late.release.set()
            late._job.result(timeout=3)
            session.tick()
            assert page.evaluate(refused) and "final" not in session.voice.observed

            start(success)
            success.release.set()
            pump(lambda: page.evaluate("!planning"))
            assert {"final", "end"} <= session.voice.observed
            assert session.voice.name == "Toolbar"
            assert page.evaluate(
                "armed && !by('run').disabled && document.activeElement===by('stop')"
            )
            assert page.evaluate(muted + " && tracks.length===3")
            button = page.frame_locator("iframe").locator("#toolbar").bounding_box()
            outline = page.locator("#outline").bounding_box()
            assert (
                button
                and outline
                and all(abs(button[k] - outline[k]) < 1 for k in button)
            )
            assert session.eval_app("clicks") == 0
            page.click("#run")
            session.tick()
            assert session.eval_app("clicks") == 1 and _opened(session)
        return {
            "synthetic": True,
            "browser_version": browser.version,
            "disputed_review_blocked": True,
            "stopped_completion_discarded": True,
            "corrected_outline_aligned": True,
            "tracks_ended": True,
            "clicks_before_approval": 0,
            "approved_clicks": 1,
        }
    finally:
        for turn in (disputed, late, success):
            turn.release.set()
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
