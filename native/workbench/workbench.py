"""Local, reviewed input for one offline Chromium document workbench."""

import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path

from playwright.async_api import async_playwright
if __package__:
    from .english import compile_request
else:
    from english import compile_request

HTML = Path(__file__).with_name("editor.html").read_text(encoding="utf-8")
CARDS = ["Draft", "Review", "Done"]
DEMO = {
    "actions": [
        {"op": "move", "at": [60, 38]}, {"op": "click", "at": [60, 38]},
        {"op": "select_all"}, {"op": "type", "text": "Ready for review."},
        {"op": "select_all"}, {"op": "copy"}, {"op": "click", "at": [350, 35]},
        {"op": "type", "text": " "}, {"op": "paste"},
        {"op": "drag", "from": [590, 160], "to": [590, 39]},
        {"op": "scroll", "at": [250, 135], "dy": 118},
    ],
    "expect": {"text": "Ready for review. Ready for review.", "order": ["Done", "Draft", "Review"], "min_scroll": 80},
}
SCHEMAS = {"move": {"at"}, "click": {"at"}, "drag": {"from", "to"}, "scroll": {"at", "dy"},
           "type": {"text"}, "select_all": set(), "copy": set(), "paste": set()}


def parse_plan(raw):
    def members(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate field")
        return dict(pairs)
    if len(raw) > 12000:
        raise ValueError("Plan is too long")
    plan = json.loads(raw, object_pairs_hook=members)
    if not isinstance(plan, dict) or set(plan) != {"actions", "expect"}:
        raise ValueError("Provide actions and expect")
    actions = plan["actions"]
    if not isinstance(actions, list) or not 1 <= len(actions) <= 40:
        raise ValueError("Provide 1–40 actions")
    for a in actions:
        if (not isinstance(a, dict) or not isinstance(a.get("op"), str)
            or a["op"] not in SCHEMAS or set(a) != {"op"} | SCHEMAS[a["op"]]):
            raise ValueError("Unknown action or fields")
        for name in ("at", "from", "to"):
            if name in a:
                p = a[name]
                if not (type(p) is list and len(p) == 2 and all(type(n) is int for n in p)
                        and 2 <= p[0] <= 757 and 2 <= p[1] <= 217):
                    raise ValueError("Point must lie inside the 760 × 220 workspace")
        if "text" in a and not (isinstance(a["text"], str) and a["text"].isprintable() and 1 <= len(a["text"]) <= 500):
            raise ValueError("Use 1–500 printable characters")
        if "dy" in a and not (type(a["dy"]) is int and 0 < abs(a["dy"]) <= 800):
            raise ValueError("Invalid wheel distance")
    e = plan["expect"]
    if (not isinstance(e, dict) or set(e) not in ({"text", "order", "min_scroll"}, {"text", "order", "scroll"})
        or not isinstance(e["text"], str) or len(e["text"]) > 4000
        or not isinstance(e["order"], list) or any(not isinstance(s, str) for s in e["order"])
        or sorted(e["order"]) != sorted(CARDS)
        or type(e.get("scroll", e.get("min_scroll"))) is not int or not 0 <= e.get("scroll", e.get("min_scroll")) <= 440):
        raise ValueError("Invalid expected document, order or scroll")
    return plan


class Interrupted(Exception):
    pass


class Driver:
    def __init__(self, page, pace):
        self.page, self.pace = page, pace
        self.jobs = asyncio.Queue()
        self.stop = asyncio.Event()
        self.reviewed = None
        self.held = False
        self.completed = []
        self.last_result = None

    def event(self, source, kind, epoch):
        if source["page"] != self.page or source["frame"] != self.page.main_frame:
            return
        if kind == "stop":
            self.stop.set()
            self.reviewed = None
        elif kind in ("review", "run"):
            self.jobs.put_nowait((kind, epoch))

    async def pause(self):
        if self.stop.is_set():
            raise Interrupted
        if self.pace:
            try:
                await asyncio.wait_for(self.stop.wait(), self.pace)
                raise Interrupted
            except TimeoutError:
                pass

    async def permit(self, epoch, expectation):
        await self.pause()
        if (self.page.url != "about:blank" or self.stop.is_set() or
            not await self.page.evaluate("arg=>wb.permit(arg)", [epoch, expectation])):
            raise Interrupted
        if self.stop.is_set():
            raise Interrupted

    async def action(self, epoch, a, bounds):
        page, op = self.page, a["op"]
        async def move(point):
            await self.permit(epoch, {"event": "pointermove", "p": point})
            await page.mouse.move(bounds[0] + point[0], bounds[1] + point[1])
        async def button(direction, point):
            await self.permit(epoch, {"event": "pointer" + direction, "p": point})
            if direction == "down":
                self.held = True
                await page.mouse.down()
            else:
                await page.mouse.up()
                self.held = False
        if op in ("click", "move", "scroll"):
            await move(a["at"])
            if op == "click":
                await button("down", a["at"])
                await button("up", a["at"])
            if op == "scroll":
                await self.permit(epoch, {"event": "wheel", "p": a["at"], "dy": a["dy"]})
                await page.mouse.wheel(0, a["dy"])
        elif op == "drag":
            src, dst = a["from"], a["to"]
            await move(src)
            await button("down", src)
            steps = max(1, math.ceil(math.dist(src, dst) / 12))
            for i in range(1, steps + 1):
                await move([round(x + (y-x)*i/steps) for x,y in zip(src,dst)])
            await button("up", dst)
        else:
            if not await page.evaluate("wb.editorFocused()"):
                raise ValueError("Click the editor before a text or shortcut action")
            if op == "type":
                for char in a["text"]:
                    await self.permit(epoch, {"event": "type", "text": char})
                    await page.keyboard.insert_text(char)
            else:
                key = {"select_all": "A", "copy": "C", "paste": "V"}[op]
                await self.permit(epoch, {"event": "key", "key": key})
                await page.keyboard.press("Alt+Shift+Key" + key)

    async def execute(self, epoch, plan, before):
        if await self.page.evaluate("wb.state()") != before:
            raise ValueError("Workspace changed after review")
        for index, action in enumerate(plan["actions"], 1):
            message = f"Step {index} of {len(plan['actions'])} · {action['op']} · Esc to stop"
            if self.stop.is_set() or not await self.page.evaluate("a=>wb.progress(a)", [epoch, message]):
                raise Interrupted
            await self.action(epoch, action, before["rect"])
            if self.stop.is_set() or not await self.page.evaluate("id=>wb.active(id)", epoch):
                raise Interrupted
            self.completed.append(action["op"])
        wanted = plan["expect"]
        for _ in range(25):
            if self.stop.is_set() or not await self.page.evaluate("id=>wb.active(id)", epoch):
                raise Interrupted
            # Independent DOM readback. The input adapter's acknowledgements
            # alone do not prove what happened to the editable document.
            result = {"text": await self.page.locator("#editor").inner_text(),
                      "order": await self.page.locator("#cards .card").all_text_contents(),
                      "scroll": await self.page.locator("#paper").evaluate("e=>e.scrollTop")}
            if (result["text"] == wanted["text"] and result["order"] == wanted["order"]
                and ((abs(result["scroll"] - wanted["scroll"]) <= 1) if "scroll" in wanted
                     else result["scroll"] >= wanted["min_scroll"])):
                return result
            await asyncio.sleep(.02)
        raise ValueError("Observed document, order or scroll differs from the reviewed result")

    async def loop(self):
        while True:
            kind, epoch = await self.jobs.get()
            if kind == "review":
                snapshot = await self.page.evaluate("id=>wb.review(id)", epoch)
                if snapshot is None:
                    continue
                try:
                    pace_ms = snapshot["state"]["pace"]
                    if type(pace_ms) is not int or not 0 <= pace_ms <= 500:
                        raise ValueError("Choose an input pace from 0 to 500 ms.")
                    if snapshot["format"] == "english":
                        plan = parse_plan(json.dumps(compile_request(snapshot["raw"], snapshot["state"])))
                    else:
                        plan = parse_plan(snapshot["raw"])
                except (TypeError, ValueError, RecursionError) as error:
                    await self.page.evaluate("a=>wb.finish(a)", [epoch, str(error), ""])
                    continue
                self.stop = asyncio.Event()
                self.last_result = None
                self.completed = []
                self.reviewed = epoch, plan, snapshot["state"]
                self.pace = pace_ms / 1000
                digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()[:10]
                details = "\n".join(f"{i}. " + json.dumps(a, ensure_ascii=False)
                                    for i, a in enumerate(plan["actions"], 1))
                details += "\nExpected result: " + json.dumps(plan["expect"], ensure_ascii=False)
                await self.page.evaluate("a=>wb.ready(a)", [epoch, f"Review {digest} · {len(plan['actions'])} actions · {pace_ms} ms per input", details])
            elif self.reviewed and self.reviewed[0] == epoch:
                _, plan, state = self.reviewed
                self.reviewed = None
                try:
                    result = await self.execute(epoch, plan, state)
                    accepted = await self.page.evaluate("a=>wb.finish(a)", [epoch, "Verified document, task order and scroll.", json.dumps(result, ensure_ascii=False)])
                    if accepted:
                        self.last_result = result
                except Interrupted:
                    await self.page.evaluate("id=>wb.abort(id)", epoch)
                except ValueError as error:
                    await self.page.evaluate("a=>wb.finish(a)", [epoch, str(error), ""])
                finally:
                    if self.held:
                        self.held = False
                        await self.page.mouse.up()
                    await self.page.evaluate("wb.drained()")
            elif kind == "run":
                await self.page.evaluate("wb.drained()")


async def run(args):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge" if args.edge else None, headless=args.headless)
        context = await browser.new_context(viewport={"width": 840, "height": 820}, offline=True,
                                            service_workers="block", permissions=[])
        attempts = []
        async def block(route):
            attempts.append(route.request.resource_type)
            await route.abort()
        await context.route("**/*", block)
        page = await context.new_page()
        driver = Driver(page, args.pace_ms / 1000)
        await page.expose_binding("workbenchEvent", driver.event)
        await page.set_content(HTML)
        await page.locator("#pace").evaluate("""(select, value) => {
            if (![...select.options].some(option => option.value === value))
                select.add(new Option('Custom · ' + value + ' ms', value))
            select.value = value
        }""", str(args.pace_ms))
        await page.locator("#plan").evaluate("(e,v)=>e.value=v", json.dumps(DEMO, indent=2))
        await page.bring_to_front()
        runner = asyncio.create_task(driver.loop())
        try:
            if args.verify:
                if __package__:
                    from .verify import check
                else:
                    from verify import check
                report = await check(page, driver)
                report.update(browser="Edge" if args.edge else "Chromium", headed=not args.headless,
                              browser_version=browser.version, network_attempts=len(attempts))
                if attempts:
                    raise ValueError("Unexpected network request")
                print(json.dumps(report, indent=2))
            else:
                print("Review your English request or expert JSON in the browser. Close its tab to exit.", flush=True)
                await page.wait_for_event("close", timeout=0)
        finally:
            driver.stop.set()
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
            await browser.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--edge", action="store_true")
    p.add_argument("--verify", action="store_true")
    display = p.add_mutually_exclusive_group()
    display.add_argument("--headless", action="store_true", default=None)
    display.add_argument("--headed", dest="headless", action="store_false", default=None)
    p.add_argument("--pace-ms", type=int, default=18)
    args = p.parse_args()
    if args.headless is None:
        args.headless = args.verify
    if not 0 <= args.pace_ms <= 500 or args.headless and not args.verify:
        p.error("Choose a pace from 0 to 500 ms. Headless mode is for verification.")
    asyncio.run(run(args))
