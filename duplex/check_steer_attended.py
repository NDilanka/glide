"""Three independently started, offline steering trials on the practice card."""

import asyncio
import base64
from time import monotonic

# Score only in memory. No observed words, timing trace or recording crosses
# this diagnostic boundary. The local panel still shows speech while listening.
INSTALL = """
() => {
  const trials=[
    ["Find the calendar","Calendar"],
    ["Show the menu actually the toolbar","Toolbar"],
    ["Where is the toolbar","Toolbar"]
  ];
  $("share").hidden=$("form").hidden=$("form").nextElementSibling.hidden=true;
  document.querySelector("h1").textContent="Voice check";
  document.querySelector("p").textContent="Start each attempt separately. When the green cue appears, read the sentence once. Each check uses your microphone locally for up to 12 seconds of listening. Only results and timing are reported.";
  const cue=document.createElement("p");
  $("start").parentElement.before(cue);
  cue.style.cssText="padding:14px;font-weight:650;border-radius:10px;background:#edf1ed";
  const rows=[];
  let trial, limit;
  function announce(){
    if(rows.length===trials.length){
      $("start").hidden=true;cue.textContent="Complete. Microphone off.";
    }else{
      cue.textContent="Trial "+(rows.length+1)+" of 3 · wait for green";
      $("start").textContent="Enable microphone for trial "+(rows.length+1);
    }
  }
  const before=paint;
  const endTrial=timeout=>{
    clearTimeout(limit);
    rows.push({
      speech:trial.speech,
      exact:trial.words?.toLowerCase().replace(/[^a-z0-9 ']/g,"").trim()===trials[rows.length][0].toLowerCase(),
      intent:trial.final===trials[rows.length][1],
      suggestion:!!trial.suggest,
      suggested_correct:trial.suggest===trials[rows.length][1],
      wrong_final:!!trial.final && trial.final!==trials[rows.length][1],
      redirected:trial.first==="Menu" && trial.final==="Toolbar",
      preview_ms:trial.firstTime,
      elapsed_ms:Math.round(performance.now()-trial.start),
      timeout
    });
    trial=null;previous();cue.style.background="#edf1ed";announce();
  };
  paint=e=>{
    before(e);
    const [kind,text]=e;
    if(kind==="ready" && rows.length<trials.length){
      trial={start:performance.now(),speech:false,firstTime:null};
      cue.textContent=trials[rows.length][0];cue.style.background="#b8efc0";
      limit=setTimeout(()=>{if(trial && active)endTrial(true)},12000);
    }
    if(!trial || !active)return;
    if(kind==="speech")trial.speech=true;
    if(kind==="partial")trial.words=text;
    if(kind==="preview" && !trial.first){
      trial.first=text;trial.firstTime=Math.round(performance.now()-trial.start);
    }
    if(kind==="suggest")trial.suggest=text;
    if(kind==="final")trial.final=text;
    if(kind==="end")endTrial(false);
  };
  let aborted=false;
  const previous=stop;
  stop=message=>{
    if(trial || active || !rows.length && message) {
      aborted=true;clearTimeout(limit);trial=null;
    }
    previous(message);
  };
  window.voiceScore=()=>({rows,aborted,done:aborted || rows.length===trials.length});
  announce();
}
"""


async def check(page, *, synthetic):
    if synthetic:
        from voice.test_followup import synthesize_question

        from .check_steer_panel import FAKES

        await page.evaluate(FAKES)
    await page.evaluate(INSTALL)
    if not synthetic:
        await page.bring_to_front()
    deadline = monotonic() + 150
    played = 0
    while monotonic() < deadline and not page.is_closed():
        result = await page.evaluate("voiceScore()")
        if result["done"]:
            break
        if synthetic and len(result["rows"]) == played and played < 3:
            pcm = synthesize_question(
                24000,
                (
                    "find the calendar",
                    "show the menu actually the toolbar",
                    "where is the toolbar",
                )[played],
            )
            await page.click("#start")
            until = monotonic() + 8
            while not await page.evaluate("ready && sequence>=2"):
                if monotonic() > until:
                    raise TimeoutError("The synthetic microphone did not start.")
                await asyncio.sleep(0.05)
            await page.evaluate("playClip", base64.b64encode(pcm).decode("ascii"))
            played += 1
        await asyncio.sleep(0.08)
    else:
        return {
            "synthetic": synthetic,
            "completed": False,
            "reason": "window closed or expired",
        }
    if not synthetic:
        await asyncio.sleep(1)
    return {
        "synthetic": synthetic,
        "completed": not result["aborted"] and len(result["rows"]) == 3,
        "trials": result["rows"],
    }
