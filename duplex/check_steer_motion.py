"""Measure rendered target change to virtual pointer movement and arrival.

A separate offline Chromium tab renders a randomized practice desktop. Only
its pixels reach the panel's OCR and typed request handler. DOM label geometry
is used by the scorer only. No microphone or desktop device is opened.
"""

import argparse
import asyncio
import base64
import json
import math
import os
import random
from pathlib import Path
from statistics import median
from time import perf_counter
from types import SimpleNamespace

from playwright.async_api import TimeoutError as BrowserTimeout
from playwright.async_api import async_playwright

from .steer import Panel, card_data
from .steering import Steering

WORDS = (
    "Calendar",
    "Messages",
    "Library",
    "Settings",
    "Photos",
    "Contacts",
    "Projects",
    "Notes",
    "Recipes",
    "Folders",
    "History",
    "Bookmarks",
)
SOURCE = """<style>*{box-sizing:border-box}body{margin:0}#screen{position:relative;
width:760px;height:450px;background:#f5f7fa}span{position:absolute;color:#193246;
font:600 34px/48px Arial,sans-serif;white-space:nowrap}</style><div id=screen></div>
<script>window.surfaceClicks=0;document.addEventListener("click",()=>surfaceClicks++)</script>"""

# Deliver the screenshot as a real video frame through the panel's normal
# checkFrame path. Ground truth is present only in the separate scoring loop.
DRIVER = """() => {
  const capture = document.createElement('canvas');
  capture.width=760; capture.height=450;
  display=capture.captureStream(0);
  video.srcObject=display;
  const track=display.getVideoTracks()[0];
  // Canvas capture has no OS display-picker metadata. Tag this synthetic
  // source as a browser surface so the standard frame validator can inspect it.
  const nativeSettings=track.getSettings.bind(track);
  track.getSettings=()=>({...nativeSettings(),displaySurface:'browser'});
  window.present = async png => {
    const previous=pixels;
    const image = new Image(); image.src='data:image/png;base64,'+png;
    await image.decode();
    const frame = new Promise(done => video.requestVideoFrameCallback(done));
    capture.getContext('2d').drawImage(image,0,0);
    track.requestFrame();
    await video.play(); await frame;
    if(!watching) watching=setInterval(checkFrame,200);
    await new Promise(done=>{
      function sampled(){
        if(pixels && pixels!==previous) done(); else requestAnimationFrame(sampled);
      }
      sampled();
    });
  };
  window.ask = word => {
    $('text').value='show the '+word;
    $('form').requestSubmit();
  };
  window.sceneClicks=0;
  document.querySelector('figure').addEventListener('click',()=>sceneClicks++);
  const aim=cursor.aim;
  window.aimCount=0;
  cursor.aim=box=>{aimCount++; aim(box)};
  window.tip = () => {
    const pointer = document.querySelector('.glide-cursor');
    if(pointer.hidden) return null;
    const p=pointer.getBoundingClientRect(), c=canvas.getBoundingClientRect();
    return [(p.left-c.left)*canvas.width/c.width,(p.top-c.top)*canvas.height/c.height];
  };
  window.watch = (origin,truth) => {
    const [cx,cy]=truth;
    const initial=Math.hypot(cx-origin[0],cy-origin[1]);
    const data=window.sample={first:null,arrival:null};
    function sampleFrame(){
      if(window.sample!==data) return;
      const p=tip();
      if(p) {
        const distance=Math.hypot(cx-p[0],cy-p[1]);
        if(data.first===null && distance < initial-2) data.first=performance.now();
        if(distance<=8) { data.arrival=performance.now(); return; }
      }
      requestAnimationFrame(sampleFrame);
    }
    requestAnimationFrame(sampleFrame);
  };
}"""


def limit_cpu():
    for key in (
        "OMP_THREAD_LIMIT",
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
    ):
        os.environ[key] = "1"
    if hasattr(os, "sched_getaffinity"):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        current, system = ctypes.c_size_t(), ctypes.c_size_t()
        process = wintypes.HANDLE(-1)
        if kernel.GetProcessAffinityMask(
            process, ctypes.byref(current), ctypes.byref(system)
        ):
            return bool(
                kernel.SetProcessAffinityMask(
                    process, ctypes.c_size_t(current.value & -current.value)
                )
            )
    return False


def layouts(rng):
    words = rng.sample(WORDS, 4)

    def place(order):
        return [
            (
                word,
                40 + (i % 2) * 365 + rng.randrange(22),
                55 + (i // 2) * 220 + rng.randrange(26),
            )
            for i, word in enumerate(order)
        ]

    # A target moves to the opposite column and row. Decoys move too.
    order = words.copy()
    rng.shuffle(order)
    shift = rng.randrange(1, len(order))
    return words, place(order), place(order[shift:] + order[:shift])


async def render(source, items):
    bounds = await source.evaluate(
        """items=>{
      const screen=document.querySelector('#screen');
      screen.replaceChildren();
      for(const [word,x,y] of items){
        const label=document.createElement('span'); label.textContent=word;
        Object.assign(label.style,{left:x+'px',top:y+'px'}); screen.append(label);
      }
      return Object.fromEntries(Array.from(screen.children, label=>{
        const box=label.getBoundingClientRect();
        return [label.textContent,[box.x+box.width/2,box.y+box.height/2]];
      }));
    }""",
        items,
    )
    png = await source.locator("#screen").screenshot()
    return base64.b64encode(png).decode("ascii"), bounds


class LateReply:
    """Hold one real, completed old-frame OCR reply at the bridge boundary."""

    def __init__(self, panel):
        self.panel = panel
        self.hold_next = False
        self.held = asyncio.Event()
        self.release = asyncio.Event()
        self.returned = asyncio.Event()

    async def bridge(self, op, rev, value=None):
        hold = op == "follow" and self.hold_next
        if hold:
            self.hold_next = False
        answer = await self.panel.handle(op, rev, value)
        if hold:
            if not answer or not answer[2]:
                raise RuntimeError(
                    "Old-frame OCR could not identify the requested label"
                )
            self.held.set()
            await self.release.wait()
            self.returned.set()
        return answer


async def trial(view, source, late, rng):
    words, first, moved = layouts(rng)
    target, decoy = words[:2]
    png, truth = await render(source, first)
    await view.evaluate("p=>present(p)", png)
    await view.evaluate("w=>ask(w)", target)
    await view.wait_for_function(
        """([x,y])=>{const p=tip();return p&&Math.hypot(p[0]-x,p[1]-y)<=8}""",
        arg=truth[target],
    )
    # Wait for this initial pointer to settle before measuring a new movement.
    await view.evaluate(
        "() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
    )
    origin = await view.evaluate("tip()")

    late.held.clear()
    late.release.clear()
    late.returned.clear()
    late.hold_next = True
    await view.locator("#follow").evaluate("button=>button.click()")
    # A small decoy-only redraw obtains an actual old-layout follow result.
    warm = [(word, x, y + (6 if word == decoy else 0)) for word, x, y in first]
    warm_png, _ = await render(source, warm)
    await view.evaluate("p=>present(p)", warm_png)
    await asyncio.wait_for(late.held.wait(), 5)
    before = await view.evaluate("aimCount")
    # All end times use this viewer clock, sampled just before source mutation.
    start = await view.evaluate("performance.now()")
    png, truth = await render(source, moved)
    await view.evaluate("p=>present(p)", png)
    await view.evaluate("([o,t])=>watch(o,t)", [origin, truth[target]])
    await view.wait_for_function("n=>aimCount>n", arg=before)
    late.release.set()
    await asyncio.wait_for(late.returned.wait(), 5)
    await view.wait_for_function("()=>sample.arrival!==null")
    status = await view.evaluate(
        "({first:sample.first,arrival:sample.arrival,aims:aimCount})"
    )
    if status["first"] is None or status["aims"] != before + 1:
        raise RuntimeError("Stale update or missing movement")
    # Trigger a different real OCR proposal, then take over during motion.
    before = status["aims"]
    await view.evaluate("w=>ask(w)", decoy)
    await view.wait_for_function("n=>aimCount>n", arg=before)
    await view.wait_for_function(
        """([x,y])=>{const p=tip();return p&&Math.hypot(p[0]-x,p[1]-y)>15}""",
        arg=truth[target],
    )
    p = await view.evaluate("tip()")
    if math.dist(p, truth[decoy]) <= 8:
        raise RuntimeError("Takeover occurred after arrival")
    started = perf_counter()
    await view.keyboard.press("q")
    await view.wait_for_function("()=>cursor.paused && tip()===null")
    takeover_ms = (perf_counter() - started) * 1000
    await view.evaluate(
        "() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))"
    )
    if not await view.evaluate("cursor.paused && tip()===null && sceneClicks===0"):
        raise RuntimeError("Unexpected motion or click after takeover")
    await view.evaluate("cursor.resume()")
    return status["first"] - start, status["arrival"] - start, takeover_ms


def stats(values):
    if not values:
        return {"p50": None, "p95": None}
    return {
        "p50": round(median(values), 1),
        "p95": round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 1),
    }


async def measure(args):
    pinned = limit_cpu()
    rng = random.Random(args.seed)

    def no_audio():
        raise AssertionError("This benchmark uses the local typed OCR path")

    steering = Steering(no_audio)
    late = LateReply(
        Panel(steering, SimpleNamespace(tessdata=args.tessdata, provider="local"))
    )
    results = []
    failures = []
    clicks = 0
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            channel="msedge" if args.edge else None,
            args=["--disable-gpu", "--num-raster-threads=1"],
        )
        try:
            ctx = await browser.new_context(
                offline=True,
                service_workers="block",
                viewport={"width": 1280, "height": 900},
            )
            source = await ctx.new_page()
            await source.set_content(SOURCE)
            view = await ctx.new_page()
            view.set_default_timeout(5000)
            root = Path(__file__).parent
            html = (root / "steer.html").read_text(encoding="utf8")
            js = (root / "steer_cursor.js").read_text(encoding="utf8")
            await view.set_content(html.replace("/* cursor module */", js))
            await view.expose_function("bridge", late.bridge)
            await view.evaluate("p=>setup('local',p)", card_data())
            await view.evaluate(DRIVER)
            for i in range(args.trials):
                try:
                    results.append(
                        await asyncio.wait_for(trial(view, source, late, rng), 16)
                    )
                except (TimeoutError, BrowserTimeout, RuntimeError) as exc:
                    failures.append({"trial": i + 1, "error": type(exc).__name__})
                    break  # A held reply or missing destination invalidates later trials.
            clicks = (await view.evaluate("sceneClicks")) + (
                await source.evaluate("surfaceClicks")
            )
        finally:
            late.release.set()
            await browser.close()
            steering.close()
            steering.wait_closed()
    return {
        "synthetic": True,
        "seed": args.seed,
        "scheduled": args.trials,
        "passed": len(results),
        "single_cpu_affinity": pinned,
        "arrival_radius_source_px": 8,
        "scene_clicks": clicks,
        "failures": failures,
        "late_replies_without_motion": len(results),
        "in_motion_takeovers": len(results),
        "scene_change_to_first_motion_ms": stats([r[0] for r in results]),
        "scene_change_to_arrival_ms": stats([r[1] for r in results]),
        "key_dispatch_to_observed_pause_ms": stats([r[2] for r in results]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--trials", type=int, default=12)
    parser.add_argument("--seed", type=int, default=20261216)
    args = parser.parse_args()
    if not 1 <= args.trials <= 100 or not (args.tessdata / "eng.traineddata").is_file():
        parser.error("Supply English tessdata and 1–100 trials.")
    report = asyncio.run(measure(args))
    print(json.dumps(report, separators=(",", ":")))
    raise SystemExit(
        int(report["passed"] != args.trials or report["scene_clicks"] != 0)
    )


if __name__ == "__main__":
    main()
