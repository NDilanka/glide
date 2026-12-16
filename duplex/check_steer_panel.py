"""Offline Playwright exercises for the actual Web Audio and OCR path."""

import asyncio
import base64
import io
from time import monotonic

from voice.test_followup import synthesize_question

from .check_steer_holdout import Case, _clip
from .stream_screen import test_card

FAKES = """
() => {
  window.tracks=[];
  window.synthetic=new AudioContext({sampleRate:24000});
  let speaker;
  window.surface="monitor";
  window.fake=document.createElement("canvas");
  fake.width=1024;fake.height=640;
  fake.getContext("2d").drawImage(card,0,0);
  navigator.mediaDevices.getDisplayMedia=async()=>{
    const share=fake.captureStream(12),track=share.getVideoTracks()[0];
    setTimeout(()=>fake.getContext("2d").drawImage(card,0,0),100);
    tracks.push(track);track.getSettings=()=>({displaySurface:surface});
    return share;
  };
  navigator.mediaDevices.getUserMedia=async()=>{
    // An interrupted fixture must never feed the next microphone track.
    speaker=synthetic.createMediaStreamDestination();
    tracks.push(...speaker.stream.getTracks());return speaker.stream;
  };
  window.log=[];
  const record=paint;
  paint=e=>{log.push([e[0],e[1]]);record(e)};
  window.playClip=async encoded=>{
    await synthetic.resume();
    const src=synthetic.createBufferSource();
    const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
    const pcm=new Int16Array(bytes.buffer);
    src.buffer=synthetic.createBuffer(1,pcm.length,24000);
    src.buffer.getChannelData(0).set(Float32Array.from(pcm,v=>v/32768));
    src.connect(speaker);src.start();
  }
}
"""


async def verify(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(type(e).__name__))
    await page.evaluate(FAKES)

    async def wait(expression):
        try:
            deadline = monotonic() + 12
            while not await page.evaluate(expression):
                if monotonic() > deadline:
                    raise TimeoutError
                await asyncio.sleep(0.03)
        except TimeoutError:
            status = await page.evaluate(
                '[$("state").textContent,sequence,log.map(e=>e[0])]'
            )
            raise RuntimeError(
                f"Stage {expression} failed, state {status}, errors {errors}"
            ) from None

    clip = base64.b64encode(
        synthesize_question(24000, "show the menu actually the toolbar", "slt")
    ).decode("ascii")
    assert await page.evaluate("!active && !mic && !display && !tracks.length")

    async def direct(text):
        await page.fill("#text", text)
        await page.press("#text", "Enter")
        await wait("!typing && !$('text').value")

    await direct("show the menu actually the toolbar")
    await wait(
        'mark.dataset.kind==="final" && !mark.hidden && parseFloat(mark.style.left)>50'
    )
    await direct("circle that")
    await wait(
        'mark.dataset.kind==="circle" && !mark.hidden && parseFloat(mark.style.left)>50'
    )
    await direct("add a note that says Keep <b>this</b>")
    assert await page.evaluate(
        '!$("note").hidden && $("note").textContent==="Keep <b>this</b>" && !$("note").children.length'
    )
    await direct("clear the drawing")
    assert await page.evaluate(
        '$("note").hidden && mark.hidden && !mic && !tracks.length'
    )
    await direct("click the menu")
    assert await page.evaluate("mark.hidden && !last && !tracks.length")
    await page.click("#share")
    await wait('tracks.length===1 && tracks[0].readyState==="ended" && !display')
    await page.click("#start")
    await wait("ready && sequence>=2")
    await page.evaluate("playClip", clip)
    await wait('mark.dataset.kind==="final" && !mark.hidden')
    assert await page.evaluate("""() => {
        const previews=log.filter(e=>e[0]==="preview").map(e=>e[1]);
        return previews.includes("Menu") && previews.at(-1)==="Toolbar"
          && $("result").textContent==="Found Toolbar" && parseFloat(mark.style.left)>50
    }""")
    before = monotonic()
    await page.keyboard.press("Escape")
    await wait(
        "!active && !mic && !node && mark.hidden && !ac && tracks.every(t=>t.readyState==='ended')"
    )
    elapsed = round((monotonic() - before) * 1000, 1)
    await page.evaluate("surface='window';log.length=0")
    await page.click("#share")
    await wait("!!pixels && !!display && !$('start').disabled")
    await page.click("#start")
    await wait("ready && sequence>=2")
    await page.evaluate("playClip", clip)
    await wait('!mark.hidden && $("result").textContent==="Found Toolbar"')
    epoch = await page.evaluate("rev")
    await page.evaluate("fake.getContext('2d').fillRect(2,2,10,10)")
    await wait(f"mark.hidden && rev>{epoch} && !ready")
    await wait(f"mark.hidden && rev>{epoch} && ready && sequence>=2")
    await direct("show the menu")
    await page.click("#follow")
    await wait(
        "following==='Menu' && !mic && !mark.hidden && parseFloat(mark.style.left)<50"
    )
    image = io.BytesIO()
    test_card(alternate=True).save(image, "PNG")
    await page.evaluate(
        """async encoded=>{
        const img=new Image();img.src='data:image/png;base64,'+encoded;
        await img.decode();fake.getContext('2d').drawImage(img,0,0);
    }""",
        base64.b64encode(image.getvalue()).decode(),
    )
    await wait("mark.hidden && following==='Menu'")
    await wait("!mark.hidden && following==='Menu' && parseFloat(mark.style.left)>50")
    await page.evaluate("fake.getContext('2d').fillRect(0,0,1024,640)")
    await wait("mark.hidden && !following && !mic")
    await page.evaluate("display.getVideoTracks()[0].dispatchEvent(new Event('ended'))")
    await wait(
        "!active && !display && !mic && !pixels && mark.hidden && tracks.every(t=>t.readyState==='ended')"
    )
    # The continuous dual-preview check above exercises a brief first outline.
    # Give the two interruption gestures a real, sustained provisional target.
    interrupt_clip = base64.b64encode(
        _clip(
            Case(
                "repair",
                "slt",
                "quiet",
                ("show the menu", "actually show the toolbar"),
                pause_ms=550,
            ),
            1,
        )
    ).decode("ascii")
    await page.evaluate("""()=>{
        window.menuPreview=()=>active && !mark.hidden && mark.dataset.kind==='preview' &&
            $('result').textContent==='Looking at Menu';
        $('stop').addEventListener('pointerdown',e=>{
            window.stoppedOnPreview=e.isTrusted && menuPreview();
        },{capture:true,once:true});
    }""")
    await page.click("#start")
    await wait("ready && sequence>=2")
    await page.evaluate("playClip", interrupt_clip)
    await wait("menuPreview()")
    await page.click("#stop")
    assert await page.evaluate("window.stoppedOnPreview===true")
    await asyncio.sleep(2)
    assert await page.evaluate(
        "!mic && !active && mark.hidden && !$('heard').textContent && !$('result').textContent && tracks.every(t=>t.readyState==='ended')"
    )
    await page.click("#start")
    await wait("ready && sequence>=2")
    await page.evaluate("playClip", interrupt_clip)
    await wait("menuPreview()")
    await page.evaluate("""()=>{
        canvas.addEventListener('pointermove',e=>{
            window.tookOverOnPreview=e.isTrusted && menuPreview();
        },{capture:true,once:true});
    }""")
    view = await page.locator("canvas").bounding_box()
    await page.mouse.move(view["x"] + 25, view["y"] + 25)
    await wait(
        "cursor.paused && !active && !mic && mark.hidden && tracks.every(t=>t.readyState==='ended')"
    )
    assert await page.evaluate("window.tookOverOnPreview===true")
    await asyncio.sleep(0.4)
    assert await page.evaluate("cursor.paused && mark.hidden && !active")
    await page.click("#resume")
    assert await page.evaluate("!cursor.paused && mark.hidden && !active")
    await page.click("#start")
    await wait("ready && sequence>=2")
    await direct("point at the menu")
    assert await page.evaluate('!active && !mic && !mark.hidden && last==="Menu"')
    await page.keyboard.press("Escape")
    assert not errors
    return {
        "follow_moved_label": True,
        "follow_missing_label_cleared": True,
        "typed_switch": True,
        "reference_circle": True,
        "note_and_clear": True,
        "unsafe_action_refused": True,
        "takeover_and_explicit_resume": True,
        "browser": page.context.browser.version,
        "synthetic": True,
        "initial_mic_off": True,
        "monitor_refused": True,
        "repair_on_card": True,
        "repair_on_window": True,
        "escape_to_checked_ms": elapsed,
        "view_change_revoked_and_resumed": True,
        "share_loss_stopped": True,
        "stopped_during_preview": True,
        "tracks_ended": True,
        "errors": len(errors),
    }
