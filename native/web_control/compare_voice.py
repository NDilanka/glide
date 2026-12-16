"""One optional, in-memory microphone comparison. Never dispatch app actions."""

import argparse
import base64
import json
from pathlib import Path
from time import monotonic

from playwright.sync_api import sync_playwright

from duplex.local_stream import _grammar, _index
from duplex.review_stream import ReviewStream
from duplex.steer_verify import Verifier
from duplex.stream_types import Scene

from .driver import HERE, Session, launch
from .voice_check import _SYNTH
from .voice_review import load_models

FRAMES = 130
SETUP_SECONDS = 300
REVIEW_SECONDS = 360
SESSION_SECONDS = 570
PROMPT = "Show the menu, actually the toolbar"


def compare(blocks, model, base, small, labels):
    from vosk import KaldiRecognizer

    # Replay the endpoint and the two streaming readers. Capture strings in
    # memory only. They reach stdout solely after reviewing the local table.
    class Trace(ReviewStream):
        first = None

        def _complete(self, transcript, other, label):
            if self.first is None:
                self.first = (transcript, other)

    # Suppress speculative inference in this offline replay. The endpoint
    # still uses the real streaming readers and activity detector.
    from concurrent.futures import Future

    trace = Trace(model, base, consent=True)
    trace.scene(Scene(1, b"practice", labels))
    trace._job = Future()
    full = [
        KaldiRecognizer(model, 24000, _grammar(_index(labels), conversational=True)),
        KaldiRecognizer(model, 24000),
    ]
    parts = [[], []]
    endpoint = None
    try:
        for i, block in enumerate(blocks, 1):
            if endpoint is None:
                trace.audio(block)
                trace.poll()
                if trace.first is not None:
                    endpoint = i * 50
            for reader, segments in zip(full, parts, strict=True):
                if reader.AcceptWaveform(block):
                    segments.append(json.loads(reader.Result()).get("text", ""))
        for reader, segments in zip(full, parts, strict=True):
            segments.append(json.loads(reader.FinalResult()).get("text", ""))
    finally:
        trace.close()
    pcm = b"".join(blocks)
    first, free = trace.first or ("", "")
    full_text, open_text = (" ".join(filter(None, p)) for p in parts)
    base_text, base_label = base.verify(pcm, labels)
    small_text, small_label = small.verify(pcm, labels)
    names = [
        "At first endpoint",
        "Open vocabulary at endpoint",
        "Full clip with labels",
        "Full clip, open vocabulary",
        "Whisper base",
        "Whisper small",
    ]
    words = [first, free, full_text, open_text, base_text, small_text]
    return {
        "endpoint_ms": endpoint,
        "base_match": base_label == "Toolbar",
        "small_match": small_label == "Toolbar",
    }, [[n, t[:180]] for n, t in zip(names, words, strict=True)]


_LAYOUT = """([sentence,seconds])=>{
  document.title='Glide · Local comparison';
  document.querySelector('h1').textContent='One local voice comparison';
  for(const id of ['choose','prepare','request','available','run']) by(id).hidden=true;
  document.querySelector('label').hidden=true;by('manual-option').hidden=true;
  document.querySelector('iframe').hidden=true;
  by('speak').title='Capture a single sample for local review';
  addEventListener('keydown',e=>{if(e.key==='Escape')window.finishCheck=true});
  by('run').before(by('speak'),' ');
  by('speak').textContent='Enable microphone';
  by('speak').style.cssText='background:#194c7a;color:white;font-weight:600;min-width:220px';
  by('scope').textContent='Wait for green, then read the sentence once.';
  by('scope').style.cssText='padding:14px;font-size:21px;font-weight:600;background:#e2ebe9';
  by('help').textContent='The microphone runs for '+seconds+' seconds. The audio stays in memory on this computer. You can review the readings before sharing. No app action will run.';
  by('review').textContent='Choose Enable microphone within five minutes and allow access in Edge.';
  window.finishCheck=false;
  by('stop').onclick=()=>{cancel('Stopped.');window.finishCheck=true;};
  const watch=new MutationObserver(()=>{
    if(by('speak').dataset.listening && !window.heard){
      window.heard=true;
      by('scope').textContent=sentence;
      by('scope').style.background='#b8efc0';
      by('review').textContent='Listening for the practice sentence only…';
      by('speak').onclick=null;
      setTimeout(()=>{if(planning)cancel('Capture expired. Microphone off.')},(seconds+0.5)*1000);
    }
  });
  watch.observe(by('speak'),{attributes:true});
}"""

_RESULTS = """([rows,privateReview,reviewSeconds])=>{
    by('scope').textContent='Review the readings. Share only if all words belong to the scripted test.';
    by('help').textContent='Choose Discard to close without returning words. Sharing sends the six displayed readings and match flags to your assistant.';
    const expiry=performance.now()+reviewSeconds*1000;
    const clock=()=>{
      const remaining=Math.max(0,Math.ceil((expiry-performance.now())/1000));
      by('review').textContent='Microphone off. Nothing has been shared. Automatic discard in '+remaining+' s.';
      if(!remaining)window.finishCheck=true;
    };
    clock();setInterval(clock,500);
    by('speak').hidden=true;
    by('stop').textContent='Discard';
    const table=document.createElement('table');
    table.style.cssText='text-align:left;margin:12px 0;max-width:100%';
    for(const [name,words] of rows){
      const row=table.insertRow();
      for(const value of [name,words||'—']){
        const cell=row.insertCell();
        cell.textContent=value;cell.style.cssText='border-bottom:1px solid #cedbd8;padding:6px 14px;overflow-wrap:anywhere';
      }
    }
    by('review').after(table);
    if(privateReview){
      by('scope').textContent='Review the readings on this computer.';
      by('help').textContent='Private mode. No readings are sent back. Choose Discard or press Escape to close.';
      by('stop').focus();
      return;
    }
    const send=document.createElement('button');
    send.id='share-words';send.textContent='Share these test words';
    send.style.cssText='background:#194c7a;color:white';
    send.onclick=e=>{if(e.isTrusted && document.hasFocus() && !window.finishCheck && performance.now()<expiry)window.shareApproved=true};
    table.after(send);
    by('stop').focus();
}"""


def run(session, models, small, synthetic, *, discard=False, private=False):
    page = session.page
    if synthetic:
        from voice.test_followup import synthesize_question

        clip = base64.b64encode(
            synthesize_question(24000, "show the menu actually the toolbar", "slt")
        ).decode()
        page.evaluate(_SYNTH)
    page.evaluate(_LAYOUT, [PROMPT, FRAMES / 20])
    page.bring_to_front()
    page.set_default_timeout(4000)
    if synthetic:
        page.click("#speak")
    started = monotonic()
    deadline = started + SETUP_SECONDS
    epoch = None
    played = False
    blocks = []
    declined = {"synthetic": synthetic, "shared": False}
    while not page.is_closed() and monotonic() < deadline:
        task, g, done, heard = page.evaluate(
            "()=>{const t=task;task='';return [t,generation,finishCheck,!!window.heard]}"
        )
        if done:
            return declined
        if task == "speak":
            epoch = g
            page.evaluate("g=>voice.ready(g)", g)
        if epoch is not None:
            packets = page.evaluate("g=>voice.drain(g)", epoch)
            if packets is None:
                if heard:
                    return declined
                epoch = None
                continue
            if heard and synthetic and not played:
                page.evaluate("playClip", clip)
                played = True
            for seq, raw in packets:
                if seq != len(blocks) or len(raw) != 3200:
                    return declined
                blocks.append(base64.b64decode(raw, validate=True))
                if len(blocks) == FRAMES:
                    break
            if len(blocks) == FRAMES:
                page.evaluate(
                    """()=>{cancel('Comparing the same audio locally…');by('scope').style.background='#e2ebe9';by('scope').textContent='Microphone off. Checking local models…';by('speak').hidden=true}"""
                )
                break
        page.wait_for_timeout(25)
    else:
        return declined
    if synthetic:
        assert page.evaluate("tracks.every(t=>t.readyState==='ended')")
    flags, rows = compare(blocks, *models, small, ("Menu", "Toolbar"))
    blocks.clear()
    if page.is_closed() or page.evaluate("finishCheck"):
        return declined
    remaining = min(REVIEW_SECONDS, int(started + SESSION_SECONDS - monotonic()))
    if remaining <= 0:
        return declined
    page.evaluate(_RESULTS, [rows, private, remaining])
    deadline = monotonic() + remaining
    if synthetic:
        if not all("toolbar" in t.lower().replace(" ", "") for _, t in rows):
            raise ValueError("Synthetic transcript mismatch")
        assert page.evaluate("document.activeElement.id==='stop'")
        if private:
            assert not page.locator("#share-words").count()
            assert page.locator("table tr").count() == 6
            page.keyboard.press("Escape")
        else:
            page.evaluate("document.getElementById('share-words').click()")
            assert not page.evaluate("!!window.shareApproved")
            page.click("#stop" if discard else "#share-words")
    while not page.is_closed() and monotonic() < deadline:
        stop, share = page.evaluate("[finishCheck,!!window.shareApproved]")
        if stop:
            return declined
        if share and not private:
            return {"synthetic": synthetic, "shared": True, **flags, "readings": rows}
        page.wait_for_timeout(80)
    return declined


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--synthetic", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-discard", action="store_true")
    mode.add_argument(
        "--private",
        action="store_true",
        help="Show the table on this computer only, with no sharing option.",
    )
    for name in ("speech-model", "question-model", "second-model"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    if args.verify_discard and not args.synthetic:
        parser.error("--verify-discard requires --synthetic")
    args.headless = args.synthetic
    models = load_models(args.speech_model, args.question_model)
    small = Verifier(args.second_model)
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            session = Session(
                browser,
                (HERE / "desk.html").read_bytes(),
                "Voice comparison",
                voice_models=models,
            )
            result = run(
                session,
                models,
                small,
                args.synthetic,
                discard=args.verify_discard,
                private=args.private,
            )
            withheld = args.verify_discard or args.private
            if args.synthetic and (
                session.page.locator("table tr").count() != 6
                or result["shared"] == withheld
                or (withheld and set(result) != {"synthetic", "shared"})
            ):
                raise ValueError("Unexpected diagnostic outcome")
        finally:
            browser.close()
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - keep private audio and words out of exception messages
        raise SystemExit("Comparison closed (" + type(exc).__name__ + ").") from None
