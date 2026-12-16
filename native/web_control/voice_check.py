"""Real browser, worklet, local models and app. Live input only in attended mode."""

import base64
import time

_SYNTH = """
() => {
  window.tracks=[];
  window.synthetic=new AudioContext({sampleRate:24000});
  let speaker;
  navigator.mediaDevices.getUserMedia=async()=>{
    speaker=synthetic.createMediaStreamDestination();
    const clone=speaker.stream.clone();tracks.push(...clone.getTracks());return clone;
  };
  window.previews=[];
  const show=voice.show;
  voice.show=(g,text,bounds)=>{show(g,text,bounds);if(bounds&&!by('outline').hidden)previews.push(text)};
  window.playClip=async encoded=>{
    await synthetic.resume();
    const src=synthetic.createBufferSource();
    const pcm=new Int16Array(Uint8Array.from(atob(encoded),c=>c.charCodeAt(0)).buffer);
    src.buffer=synthetic.createBuffer(1,pcm.length,24000);
    src.buffer.getChannelData(0).set(Float32Array.from(pcm,v=>v/32768));
    src.connect(speaker);src.start();
  }
}
"""


def _opened(session):
    return session.eval_app("""document.getElementById('toolbar').getAttribute('aria-expanded')==='true'
        && document.getElementById('menu').getAttribute('aria-expanded')==='false'
        && !!document.getElementById('bold').getClientRects().length""")


def _practice_layout(page, direct=False):
    page.evaluate(
        """direct=>{
      document.title='Glide · Voice practice';
      document.querySelector('h1').textContent='Voice practice · Open the toolbar';
      for(const id of ['choose','prepare','request','available']) by(id).hidden=true;
      document.querySelector('label').hidden=true;by('manual-option').hidden=true;
      by('scope').textContent='First, enable your microphone. Wait for the green cue.';
      const cue=by('scope');
      const monitor=new MutationObserver(()=>{
        if (by('speak').dataset.listening) {
          by('speak').onclick=null;
          cue.textContent=direct?'Say once · “Show the toolbar”':'Say once · “Show the menu, actually the toolbar”';
          cue.style.background='#b8efc0';
        } else {
          cue.textContent=armed ? 'Check the green outline before approving.' :
            planning ? 'Wait for the green cue.' : 'Microphone off. Check the status below.';
          if (!planning && !armed && by('speak').onclick && by('speak').textContent!=='Enable microphone') {
            by('speak').textContent='Enable microphone';
          }
          if (!planning && !by('speak').onclick && !by('speak').disabled) by('speak').disabled=true;
          cue.style.background='#e2ebe9';
        }
      });
      monitor.observe(by('speak'),{attributes:true,childList:true});
      // Each offer uses a new Run button, so an old press cannot approve it.
      monitor.observe(document.querySelector('main'),{attributes:true,subtree:true,attributeFilter:['disabled']});
      by('scope').style.cssText='font-size:19px;font-weight:600;margin:12px 0 16px;padding:12px;border-radius:8px;background:#e2ebe9';
      by('run').before(by('speak'),' ');
      by('speak').textContent='Enable microphone';
      by('speak').style.cssText='background:#194c7a;color:white;font-weight:600;min-width:210px';
      by('help').textContent='Run only if Toolbar has a green outline. Press Stop for any other result.';
      by('review').textContent='Choose voice, then allow microphone access. Audio stays on this device.';
      by('review').style.cssText='min-height:2.9em;font-weight:600';
      by('speak').addEventListener('click',()=>{
        window.requested=true;
      });
      by('stop').addEventListener('click',()=>window.finished=true);
    }""",
        direct,
    )
    page.bring_to_front()


def _attended(session, direct):
    page = session.page
    _practice_layout(page, direct)
    result = {
        "synthetic": False,
        "started": False,
        "stopped": False,
        "expired": False,
        "listening": False,
        "waiting_permission": False,
        "permission_denied": False,
        "audio_opened": False,
        "focus_changed": False,
        "capture_failed": False,
        "request_expired": False,
        "reviewed": False,
        "matched": False,
        "approved": False,
        "verified": False,
    }
    deadline = time.monotonic() + 300
    started = None
    while time.monotonic() < deadline and not page.is_closed():
        action = session.tick()
        if action == "run":
            result["approved"] = True
        active, hearing, armed, finished, requested = page.evaluate(
            "[planning,by('speak').textContent==='Listening…',armed,!!window.finished,!!window.requested]"
        )
        waiting, denied, opened = (
            page.evaluate("""[by('speak').textContent==='Waiting for permission…',
            by('review').textContent.startsWith('Microphone access was denied'),
            by('speak').textContent==='Starting microphone…']""")
        )
        focus, failed, expired = page.evaluate("""()=>{
            const message=by('review').textContent;
            return [/^(Focus |Window hidden)/.test(message),message.startsWith('Voice stopped'),message.startsWith('Voice request expired')];
        }""")
        result["focus_changed"] |= focus
        result["capture_failed"] |= failed
        result["request_expired"] |= expired
        result["waiting_permission"] |= waiting
        result["permission_denied"] |= denied
        result["audio_opened"] |= opened or hearing
        result["stopped"] = finished
        if active or requested:
            result["started"] = True
        if hearing and started is None:
            started = time.monotonic()
            result["listening"] = True
        if armed and not result["reviewed"]:
            result["reviewed"] = True
            result["matched"] = session.voice.name == "Toolbar"
            if started:
                result["listen_to_review_ms"] = round(
                    (time.monotonic() - started) * 1000
                )
            if not result["matched"]:
                page.evaluate("cancel('Incorrect selection. No click.')")
                break
        if result["approved"]:
            result["verified"] = _opened(session) and page.evaluate(
                "by('review').textContent.startsWith('Completed.')"
            )
            break
        if finished or (result["listening"] and not active and not armed):
            break
        page.wait_for_timeout(40)
    result["expired"] = time.monotonic() >= deadline
    if not page.is_closed():
        if result["verified"]:
            page.evaluate(
                "cancel('Toolbar opened. Practice complete. Microphone off.')"
            )
        elif result["expired"]:
            page.evaluate("cancel('Practice expired. Microphone off.')")
        elif not result["stopped"]:
            # Keep the local reason readable without returning any of its text.
            page.wait_for_timeout(5000)
        if not page.is_closed():
            page.wait_for_timeout(1200)
    result["direct_cue"] = direct
    for kind in ("speech", "preview", "suggest", "final", "end", "error", "gap"):
        result[kind] = kind in session.voice.observed
    return result


def check(session, *, attended, direct=False):
    if attended:
        return _attended(session, direct)
    if not __debug__:
        raise ValueError("Verification requires assertions enabled.")
    from duplex.check_steer_holdout import Case, _clip
    from voice.test_followup import synthesize_question

    page = session.page
    page.set_viewport_size({"width": 840, "height": 780})
    page.evaluate(_SYNTH)
    page.set_default_timeout(4000)
    clip = base64.b64encode(
        synthesize_question(24000, "show the menu actually the toolbar", "slt")
    ).decode("ascii")
    session.eval_app(
        """globalThis.clicks=[];document.addEventListener('click',e=>clicks.push(e.target.id),true)"""
    )

    def wait(condition):
        deadline = time.monotonic() + 18
        while not page.evaluate(condition):
            session.tick()
            if (
                time.monotonic() >= deadline
                or page.evaluate("!planning && !armed && !task")
                and not page.evaluate(condition)
            ):
                raise RuntimeError(
                    "Failed "
                    + condition
                    + " "
                    + str(
                        page.evaluate(
                            "[by('review').textContent,previews,tracks.length]"
                        )
                    )
                )
            page.wait_for_timeout(30)

    def listen(audio=clip):
        page.evaluate("previews.length=0")
        page.click("#speak")
        wait("by('speak').textContent==='Listening…'")
        page.wait_for_timeout(180)
        page.evaluate("playClip", audio)

    closed = "tracks.every(t=>t.readyState==='ended')"
    stopped = (
        "!armed && !planning && by('run').disabled && by('outline').hidden && " + closed
    )
    assert page.evaluate(stopped + " && !tracks.length && isSecureContext")
    assert session.eval_app("!document.featurePolicy.allowsFeature('microphone')")
    page.evaluate("""()=>{
          window.fakeInput=navigator.mediaDevices.getUserMedia;
          navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('Denied','NotAllowedError')};
        }""")
    page.click("#speak")
    wait("by('review').textContent.startsWith('Microphone access was denied')")
    assert page.evaluate(stopped + " && !tracks.length")
    page.evaluate("""()=>{
        navigator.mediaDevices.getUserMedia=async()=>{
          window.dispatchEvent(new Event('blur'));
          await new Promise(resolve=>setTimeout(resolve,150));
          return fakeInput();
        };
    }""")

    listen()
    page.evaluate("window.dispatchEvent(new Event('blur'))")
    session.tick()
    assert page.evaluate(stopped)
    page.evaluate("()=>{navigator.mediaDevices.getUserMedia=fakeInput}")
    listen()
    page.evaluate("tracks.at(-1).stop()")
    session.tick()
    assert page.evaluate(stopped)
    listen()
    wait("previews.length>0")
    assert page.evaluate("!armed && by('run').disabled")
    page.keyboard.press("Escape")
    session.tick()
    assert page.evaluate(stopped)
    listen()
    session.eval_app(
        "document.body.setAttribute('data-change',1);document.body.removeAttribute('data-change')"
    )
    session.tick()
    assert page.evaluate(stopped)

    def paused(continuation):
        case = Case(
            "repair", "slt", "quiet", ("show the menu", continuation), pause_ms=950
        )
        return base64.b64encode(_clip(case, 1)).decode("ascii")

    # An initial, complete request is followed by a pause, then a veto.
    # No approval may be offered even briefly before the veto arrives.
    listen(paused("actually never mind"))
    wait("!planning || armed")
    assert page.evaluate(stopped)
    assert "end" in session.voice.observed and "final" not in session.voice.observed
    assert not session.eval_app("clicks")
    listen(paused("actually the toolbar"))
    wait("armed")
    assert session.voice.name == "Toolbar" and page.evaluate(closed)
    assert not session.eval_app("clicks")
    page.click("#stop")
    session.tick()
    assert page.evaluate(stopped)
    direct_clip = base64.b64encode(
        synthesize_question(24000, "show the toolbar", "slt")
    ).decode("ascii")
    listen(direct_clip)
    wait("armed")
    assert {"speech", "final", "end"} <= session.voice.observed
    assert session.voice.name == "Toolbar" and page.evaluate(closed)
    session.eval_app("document.getElementById('toolbar').style.marginLeft='8px'")
    page.click("#run")
    session.tick()
    assert page.evaluate(stopped) and not session.eval_app("clicks")
    _practice_layout(page)
    assert page.evaluate("by('speak').textContent==='Enable microphone'")
    listen()
    assert page.evaluate("by('scope').textContent.startsWith('Say once')")
    wait("armed")
    assert page.evaluate(
        """previews.some(v=>v.endsWith('Menu')) && previews.at(-1).endsWith('Toolbar')"""
    )
    assert page.evaluate(closed) and session.voice.name == "Toolbar"
    box = page.frame_locator("iframe").locator("#toolbar").bounding_box()
    outline = page.locator("#outline").bounding_box()
    assert all(abs(box[k] - outline[k]) < 1 for k in box), (box, outline)
    assert not _opened(session) and not session.eval_app("clicks")
    assert page.evaluate("document.activeElement===by('stop')")
    page.keyboard.press("Shift+Tab")
    assert page.evaluate("document.activeElement===by('run')")
    page.keyboard.press("Enter")
    session.tick()
    session.tick()
    assert _opened(session) and session.eval_app("clicks") == ["toolbar"]
    assert page.evaluate(
        stopped + " && by('review').textContent.startsWith('Completed.')"
    )
    return {
        "synthetic": True,
        "browser_version": session.context.browser.version,
        "app_mic_denied": True,
        "escape_during_preview": True,
        "changed_then_restored_blocked": True,
        "stale_approval_blocked": True,
        "corrected_preview": True,
        "outline_aligned": True,
        "tracks_stopped": True,
        "keyboard_approval": True,
        "direct_proposal": True,
        "paused_correction": True,
        "paused_veto": True,
        "permission_denial_blocked": True,
        "cue_after_audio": True,
        "permission_focus_return": True,
        "listening_blur_stopped": True,
        "track_loss_blocked": True,
        "clicks_before_approval": 0,
        "clicks_after_approval": 1,
        "toolbar_verified": True,
    }
