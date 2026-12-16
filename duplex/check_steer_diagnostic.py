"""Compare recognizers on the same ephemeral practice audio after local permission."""

import argparse
import asyncio
import base64
import json
from pathlib import Path

from playwright.async_api import async_playwright
from vosk import KaldiRecognizer, Model, SetLogLevel

from .local_stream import LocalStream, _grammar, _index
from .steer import PAGE, card_data
from .stream_screen import read_scene, test_card

BLOCKS = 110
PROMPTS = (
    "Find the calendar",
    "Show the menu actually the toolbar",
    "Where is the toolbar",
)


def compare(pcm, model, scene, verifier):
    """Replay the exact browser blocks with native and fixed boundaries."""
    labels = scene.labels + scene.ambiguous * 2
    readers = [
        KaldiRecognizer(model, 24000, _grammar(_index(labels))),
        KaldiRecognizer(model, 24000),
    ]
    words = [[], []]
    live = LocalStream(model, consent=True)
    live.scene(scene)
    first = ""
    end = None
    target = ""
    for i in range(BLOCKS):
        block = pcm[i * 2400 : (i + 1) * 2400]
        for j, reader in enumerate(readers):
            if reader.AcceptWaveform(block):
                words[j].append(json.loads(reader.Result()).get("text", ""))
        if end is None:
            live.audio(block)
            for event in live.poll():
                if event.kind == "partial":
                    first = event.text
                if event.kind == "final":
                    target = event.text
                if event.kind == "end":
                    end = (i + 1) * 50
    live.close()
    for j, reader in enumerate(readers):
        words[j].append(json.loads(reader.FinalResult()).get("text", ""))
    transcript, selected = verifier.verify(pcm, labels)
    result = {
        "early": first,
        "constrained": " ".join(filter(None, words[0])),
        "free": " ".join(filter(None, words[1])),
        "verified": transcript,
    }
    return {
        **{k: v[:180] for k, v in result.items()},
        "endpoint_ms": end,
        "early_target": target,
        "verified_target": selected,
    }


INSTALL = """
([prompts,count]) => {
  $("share").hidden=$("form").hidden=$("form").nextElementSibling.hidden=true;
  document.querySelector("h1").textContent="Compare speech";
  document.querySelector("p").textContent="For each test, enable audio and read the green sentence once. The mic turns off after 5.5 seconds. Audio stays in memory here. Review all results before sharing.";
  const info=document.createElement("div"), cue=document.createElement("p"), send=document.createElement("button");
  $("start").parentElement.before(cue);document.querySelector("aside").after(info,send);
  cue.style.cssText="padding:14px;font-weight:650;border-radius:10px;background:#edf1ed";
  send.textContent="Share these test words and timings";send.hidden=true;
  let idx=0, done=false, allowed=false, rows=[];
  const close=stop;
  stop=message=>{done=true;close(message)};
  const announce=()=>{
    cue.textContent="Trial "+(idx+1)+" of 3 · wait for green";
    cue.style.background="#edf1ed";
    $("start").textContent="Enable microphone for trial "+(idx+1);
  };
  announce();
  // Keep the normal browser capture and worklet, but use a fixed test window.
  begin=token=>{
    if(token!==rev)return;
    sequence=backlog=0;ready=true;
    node.port.postMessage(token);
    cue.style.background="#b8efc0";cue.textContent=prompts[idx];
    state("Listening · 5.5 seconds",true);
    const handle=node.port.onmessage;
    node.port.onmessage=async e=>{
      if(!ready || rev!==token || sequence>=count)return;
      const sent=handle(e);
      if(sequence!==count)return;
      ready=false;mute();
      $("start").disabled=true;
      cue.style.background="#edf1ed";cue.textContent="Checking the same audio locally…";state("Microphone off");
      await sent;
      if(rev!==token)return;
      const result=await window.bridge("decode",token);
      if(rev!==token || !result)return stop("Check stopped");
      rows.push(result);idx++;
      const item=document.createElement("p");
      item.style.cssText="font-size:14px;overflow-wrap:anywhere;white-space:pre-line";
      item.textContent="Trial "+idx+" · early "+(result.endpoint_ms??"–")+" ms · fixed 5500 ms\\n"+
        [["First reading",result.early],["Full reading",result.constrained],["Open vocabulary",result.free],["Whisper",result.verified],
         ["First target",result.early_target],["Whisper target",result.verified_target]].map(([name,v])=>name+" · "+(v||"—")).join("\\n");
      info.appendChild(item);limits();
      if(idx===prompts.length){
        cue.textContent="Check the three readings below. Close without sharing or select Share.";
        $("start").hidden=true;send.hidden=false;
        send.scrollIntoView({block:"nearest"});
      }else announce();
    };
  };
  send.onclick=()=>{if(idx===prompts.length){allowed=done=true;send.disabled=true}};
  window.reading=()=>({done,idx,rows:allowed?rows:[]});
}
"""


async def run(args, model, verifier):
    scene, _ = read_scene(test_card(), args.tessdata, 1)
    audio = bytearray()
    revision = 0
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            headless=args.verify,
            args=["--disable-gpu"],
        )
        ctx = await browser.new_context(
            offline=True, accept_downloads=False, service_workers="block"
        )
        html = Path(__file__).with_name("steer.html").read_text(encoding="utf8")
        script = Path(__file__).with_name("steer_cursor.js").read_text(encoding="utf8")

        async def route(r):
            if r.request.url == PAGE and r.request.is_navigation_request():
                await r.fulfill(
                    body=html.replace("/* cursor module */", script),
                    content_type="text/html; charset=utf-8",
                )
            else:
                await r.abort()

        await ctx.route("**/*", route)
        page = await ctx.new_page()
        await page.goto(PAGE)

        async def bridge(source, op, rev, value=None):
            nonlocal revision
            if (
                source["page"] != page
                or source["frame"] != page.main_frame
                or page.url != PAGE
                or type(rev) is not int
                or rev < revision
            ):
                return False
            if rev > revision or op == "stop":
                audio.clear()
                revision = rev
            if op == "audio" and len(audio) < BLOCKS * 2400:
                n, data = value
                if n * 2400 != len(audio) or len(data) != 3200:
                    return False
                audio.extend(base64.b64decode(data, validate=True))
                return True
            if op == "decode" and len(audio) == BLOCKS * 2400:
                buf = bytes(audio)
                audio.clear()
                data = await asyncio.to_thread(compare, buf, model, scene, verifier)
                return data if revision == rev else False
            return False

        await page.expose_binding("bridge", bridge)
        await page.evaluate("p=>setup('local',p)", card_data())
        if args.verify:
            from voice.test_followup import synthesize_question

            from .check_steer_panel import FAKES

            await page.evaluate(FAKES)
        await page.evaluate(INSTALL, [PROMPTS, BLOCKS])
        await page.bring_to_front()
        played = 0
        async with asyncio.timeout(210):
            while not page.is_closed():
                state = await page.evaluate("reading()")
                if state["done"]:
                    return state["rows"]
                if args.verify and played == state["idx"]:
                    if played == len(PROMPTS):
                        await page.get_by_text("Share these test words").click()
                        played += 1
                    else:
                        pcm = synthesize_question(24000, PROMPTS[played].lower())
                        await page.click("#start")
                        for _ in range(150):
                            if await page.evaluate("ready && sequence>=2"):
                                break
                            await asyncio.sleep(0.04)
                        else:
                            raise RuntimeError("Synthetic stream failed")
                        await page.evaluate(
                            "playClip", base64.b64encode(pcm).decode("ascii")
                        )
                        played += 1
                await asyncio.sleep(0.08)
    return []


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "question-model", "tessdata"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--edge", action="store_true")
    p.add_argument("--verify", action="store_true")
    opts = p.parse_args()
    from .steer_verify import Verifier

    SetLogLevel(-2)
    try:
        rows = asyncio.run(
            run(opts, Model(str(opts.model.resolve())), Verifier(opts.question_model))
        )
    except Exception as exc:  # noqa: BLE001 - never include private media or text in errors
        raise SystemExit(
            "Local comparison closed (" + type(exc).__name__ + ")."
        ) from None
    print(json.dumps({"synthetic": opts.verify, "approved_rows": rows}))
