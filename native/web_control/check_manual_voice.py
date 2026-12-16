"""Exercise manual turn boundaries in a disposable app with generated microphone data."""

import argparse
import base64
import json
from pathlib import Path
from time import monotonic

from playwright.sync_api import sync_playwright

from duplex.check_steer_holdout import Case, _clip

from .driver import HERE, Session, launch
from .voice_check import _SYNTH, _opened
from .voice_review import load_models


def check(session):
    page = session.page
    page.set_default_timeout(4000)
    page.set_viewport_size({"width": 960, "height": 760})
    page.evaluate(_SYNTH)
    page.evaluate("""()=>{
      const CaptureNode=AudioWorkletNode;
      window.AudioWorkletNode=class extends CaptureNode {
        constructor(...args){super(...args);window.captureNode=this;}
      };
    }""")
    session.eval_app(
        "globalThis.clicks=[];document.addEventListener('click',e=>clicks.push(e.target.id),true)"
    )
    closed = "tracks.every(t=>t.readyState==='ended')"
    stopped = (
        "!armed && !planning && by('run').disabled && by('outline').hidden && " + closed
    )

    def wait(predicate, seconds=15):
        start = monotonic()
        while not page.evaluate(predicate):
            session.tick()
            if monotonic() - start > seconds:
                raise RuntimeError(
                    "Timed out: "
                    + predicate
                    + " / "
                    + page.evaluate("by('review').textContent")
                )
            page.wait_for_timeout(25)
        return round((monotonic() - start) * 1000)

    def listen():
        assert page.evaluate(stopped)
        page.click("#speak")
        wait("!by('voice-done').hidden && !by('voice-done').disabled")
        assert page.evaluate(
            "document.activeElement===by('voice-done') && by('speak').hidden && !armed && planning && by('run').disabled"
        )
        assert session.voice.manual and not session.voice.sealed

    # FFmpeg startup varies by host. Synthesize before opening the stream
    # so recording never blocks the browser's bounded worklet queue.
    clips = {}
    for phrase in (
        "show the menu",
        "show the toolbar",
        "actually never mind",
        "actually the toolbar",
    ):
        pcm = _clip(Case("manual", "slt", "quiet", (phrase,)), 21)
        # End 300 ms after the phrase. Only the user may finish this turn.
        clips[phrase] = pcm[: -1800 * 48]

    def speak(phrase):
        audio = clips[phrase]
        page.evaluate("playClip", base64.b64encode(audio).decode("ascii"))
        until = monotonic() + len(audio) / 48000
        while monotonic() < until:
            session.tick()
            page.wait_for_timeout(20)
        assert page.evaluate("planning && !armed && by('run').disabled"), page.evaluate(
            "[by('review').textContent,tracks.length,by('speak').textContent,voice.timing(generation),document.hasFocus()]"
        )

    def pause():
        until = monotonic() + 2.5
        while monotonic() < until:
            session.tick()
            assert page.evaluate("planning && !armed && by('run').disabled"), (
                page.evaluate(
                    "[by('review').textContent,tracks.length,by('speak').textContent,voice.timing(generation),document.hasFocus()]"
                )
            )
            page.wait_for_timeout(25)
        assert not ({"end", "final", "error", "gap"} & session.voice.observed)
        assert not session.eval_app("clicks")

    def finish(keyboard=False):
        if keyboard:
            page.keyboard.press("Enter")
        else:
            page.click("#voice-done")
        # The physical track must be stopped even before the next host tick.
        assert page.evaluate(closed + " && !armed && by('run').disabled")
        assert not session.eval_app("clicks")

    if not __debug__:
        raise RuntimeError("Run the check with assertions enabled.")
    assert page.evaluate(stopped + " && !tracks.length && !by('manual').checked")
    page.check("#manual")
    listen()
    page.evaluate("by('voice-done').click()")
    assert page.evaluate("tracks.at(-1).readyState==='live'")
    page.keyboard.press("Escape")
    session.tick()
    assert page.evaluate(stopped)
    # Keep the native activation held across cancellation. Its release belongs
    # to the old Done control and must never act as a fresh Start click.
    for gesture in ("pointer_escape", "pointer_mute", "space_escape"):
        listen()
        count = page.evaluate("tracks.length")
        if gesture == "space_escape":
            page.keyboard.down("Space")
        else:
            page.locator("#voice-done").hover()
            page.mouse.down()
        if gesture == "pointer_mute":
            page.evaluate("tracks.at(-1).dispatchEvent(new Event('mute'))")
        else:
            page.keyboard.press("Escape")
        assert page.evaluate(stopped)
        if gesture == "space_escape":
            page.keyboard.up("Space")
        else:
            page.mouse.up()
        session.tick()
        assert page.evaluate(stopped + " && !task && !by('speak').hidden")
        assert page.evaluate("tracks.length") == count

    # Isolate the shell's queue from worklet scheduling. Pump all earlier
    # real packets before delivering exactly twelve more through its handler.
    for overflow in (False, True):
        listen()
        page.evaluate("""()=>{
          window.deliverPacket=captureNode.port.onmessage;
          captureNode.port.onmessage=null;
        }""")
        session.tick()
        page.evaluate(
            """()=>{for(let i=0;i<12;i++) deliverPacket({data:new ArrayBuffer(2400)})}"""
        )
        if overflow:
            page.evaluate("deliverPacket({data:new ArrayBuffer(2400)})")
            assert page.evaluate(stopped)
        else:
            finish()
            page.evaluate("deliverPacket({data:'finished'})")
            assert page.evaluate("""()=>{
              const tail=voice.drain(generation);
              return tail?.length===13 && tail.at(-1)[1]===null &&
                tail.slice(0,-1).every(([seq,pcm],i)=>
                  typeof pcm==='string' && atob(pcm).length===2400 && seq+1===tail[i+1][0]);
            }""")
            page.click("#stop")
        session.tick()
        assert page.evaluate(stopped)

    listen()
    finish()
    wait(stopped)
    assert not session.eval_app("clicks")

    listen()
    speak("show the menu")
    pause()
    speak("actually never mind")
    finish()
    wait(stopped)
    assert "end" in session.voice.observed and "final" not in session.voice.observed
    assert not session.eval_app("clicks")

    listen()
    speak("show the toolbar")
    finish()
    until = monotonic() + 4
    while not session.voice.sealed:
        session.tick()
        assert monotonic() < until and page.evaluate("planning && !armed")
        page.wait_for_timeout(10)
    page.click("#stop")
    session.tick()
    assert page.evaluate(stopped)
    assert not session.eval_app("clicks")

    listen()
    speak("show the menu")
    pause()
    speak("actually the toolbar")
    finish(keyboard=True)
    delay = wait("armed || !planning")
    assert page.evaluate(
        "armed && !by('run').disabled && document.activeElement===by('stop')"
    )
    assert session.voice.name == "Toolbar" and not _opened(session)
    assert not session.eval_app("clicks")
    assert page.evaluate(closed)
    page.click("#run")
    session.tick()
    session.tick()
    assert _opened(session) and session.eval_app("clicks") == ["toolbar"]
    assert page.evaluate(stopped)
    return {
        "browser_version": session.context.browser.version,
        "synthetic": True,
        "pause_ms": 2500,
        "mic_off_at_finish": True,
        "silent_refused": True,
        "escape_cancelled": True,
        "late_cancellation": True,
        "stop_after_finish": True,
        "keyboard_finish": True,
        "full_queue_keeps_end_marker": True,
        "cancelled_finish_gestures_keep_mic_off": True,
        "corrected_target": True,
        "finish_to_review_ms": delay,
        "clicks_before_approval": 0,
        "clicks_after_approval": 1,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    for name in ("speech-model", "question-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--review-parakeet")
    args = parser.parse_args()
    args.headless = True
    models = load_models(
        args.speech_model, args.question_model, review_parakeet=args.review_parakeet
    )
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            session = Session(
                browser,
                (HERE / "desk.html").read_bytes(),
                "Voice review",
                voice_models=models,
            )
            result = check(session)
        finally:
            browser.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
