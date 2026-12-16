"""Run reviewed semantic actions inside a disposable, offline browser window."""

import argparse
import http.client
import ipaddress
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

if __package__:
    from .intent import Planner
else:
    from intent import Planner

HERE = Path(__file__).resolve().parent
SHELL = "https://review.glide.invalid/"
SHELL_CSP = (
    "default-src 'none'; script-src 'unsafe-inline' blob:; worker-src blob:; "
    "style-src 'unsafe-inline'; frame-src https://app.glide.invalid; "
    "base-uri 'none'; form-action 'none'"
)
APP = "https://app.glide.invalid/"
LIMIT = 4 * 1024 * 1024
CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; sandbox allow-scripts"
)
QUOTE = r'"([^"\r\n]{1,240})"'


def parse(request):
    if len(request) > 2000:
        raise ValueError("Instruction too long.")
    # Split only outside quoted labels and values.
    clauses = re.split(
        r'(?i)(?:\s*,?\s+then\s+|\s*;\s*)(?=(?:[^"]*"[^"]*")*[^"]*$)',
        request.strip().rstrip("."),
    )
    if len(clauses) > 8:
        raise ValueError("Use up to eight steps.")
    steps = []
    for clause in clauses:
        for kind, pattern in [
            ("click", "click " + QUOTE + "(?: and see " + QUOTE + ")?"),
            ("fill", "fill " + QUOTE + " with " + QUOTE),
            ("select", "select " + QUOTE + " from " + QUOTE),
        ]:
            match = re.fullmatch(pattern, clause.strip(), re.IGNORECASE)
            if match:
                values = match.groups()
                if kind == "select":
                    values = values[::-1]
                steps.append(
                    {
                        "kind": kind,
                        "label": values[0],
                        "value": values[1] if kind != "click" else "",
                        "expect": values[1] if kind == "click" else None,
                    }
                )
                break
        else:
            raise ValueError(
                'Use click "Label", fill "Label" with "Text", or select "Option" from "Label".'
            )
    return steps


def load_target(filename=None, url=None):
    if filename:
        path = Path(filename).expanduser().resolve(strict=True)
        if (
            path.suffix.lower() not in {".html", ".htm"}
            or not path.is_file()
            or path.stat().st_size > LIMIT
        ):
            raise ValueError("Select a regular HTML file under 4 MiB.")
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        name = path.name
    else:
        parts = urlsplit(url or "")
        host = "127.0.0.1" if parts.hostname == "localhost" else parts.hostname
        if (
            parts.scheme != "http"
            or not host
            or not ipaddress.ip_address(host).is_loopback
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "Select an HTTP loopback page without credentials, query or fragment."
            )
        conn = http.client.HTTPConnection(host, parts.port or 80, timeout=4)
        try:
            conn.request("GET", parts.path or "/", headers={"Accept": "text/html"})
            response = conn.getresponse()
            if (
                response.status != 200
                or response.headers.get_content_type() != "text/html"
            ):
                raise ValueError("Selected URL must directly return an HTML page.")
            data = response.read(LIMIT + 1)
        finally:
            conn.close()
        name = url
    if len(data) > LIMIT:
        raise ValueError("Page exceeds 4 MiB.")
    return data, name


class Session:
    def __init__(self, browser, data, name, planner=None, *, voice_models=None):
        self.voice = None
        self.planner = planner
        self.context = browser.new_context(
            accept_downloads=False, service_workers="block", offline=True
        )
        self.page = self.context.new_page()
        shell = (HERE / "shell.html").read_text(encoding="utf8")
        serve_shell = voice_models is not None
        if serve_shell:
            shell += (
                "<script>"
                + (HERE / "voice.js").read_text(encoding="utf8")
                + "</script>"
            )
        served = False

        def route(req):
            nonlocal served, serve_shell
            if (
                serve_shell
                and req.request.url == SHELL
                and req.request.method == "GET"
                and req.request.is_navigation_request()
                and req.request.frame == self.page.main_frame
            ):
                serve_shell = False
                req.fulfill(
                    body=shell,
                    headers={
                        "Content-Type": "text/html; charset=utf-8",
                        "Content-Security-Policy": SHELL_CSP,
                        "Permissions-Policy": "microphone=(self), camera=(), display-capture=()",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return
            if req.request.url == APP and req.request.method == "GET" and not served:
                served = True
                req.fulfill(
                    body=data,
                    status=200,
                    headers={
                        "Content-Type": "text/html; charset=utf-8",
                        "Content-Security-Policy": CSP,
                        "Referrer-Policy": "no-referrer",
                    },
                )
            else:
                req.abort()

        self.context.route("**/*", route)
        self.context.route_web_socket("**/*", lambda socket: socket.close())
        self.context.on("page", lambda p: p.close() if p != self.page else None)
        self.page.on("dialog", lambda dialog: dialog.dismiss())
        self.page.on("filechooser", lambda chooser: chooser.set_files([]))
        if serve_shell:
            self.page.goto(SHELL)
        else:
            self.page.set_content(shell)
        with self.page.expect_event(
            "framenavigated", predicate=lambda frame: frame.url == APP, timeout=15000
        ) as committed:
            self.page.evaluate(
                """([name,url])=>{
                by('scope').textContent='Offline copy of '+name;
                document.querySelector('iframe').src=url;
            }""",
                [name, APP],
            )
        app_frame = committed.value
        app_frame.locator("body").wait_for(state="attached", timeout=15000)
        self.top_cdp = self.context.new_cdp_session(self.page)
        self.top_cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
        self.cdp = self.top_cdp
        tree = self.cdp.send("Page.getFrameTree")["frameTree"]
        frames = [
            f["frame"] for f in tree.get("childFrames", []) if f["frame"]["url"] == APP
        ]
        if not frames:
            # A dedicated renderer owns the sandboxed frame on site-isolated builds.
            self.cdp = self.context.new_cdp_session(app_frame)
            root = self.cdp.send("Page.getFrameTree")["frameTree"]["frame"]
            frames = [root] if root["url"] == APP else []
        if len(frames) != 1:
            raise ValueError("Selected app did not open in its isolated frame.")
        self.world = self.cdp.send(
            "Page.createIsolatedWorld",
            {"frameId": frames[0]["id"], "worldName": "Glide semantic controls"},
        )["executionContextId"]
        self.eval_app((HERE / "control.js").read_text(encoding="utf8"))
        self.steps = []
        if self.planner:
            self.page.evaluate("""()=>{
                by('help').textContent='Ask in English about one visible control, or use quoted commands for a sequence. Review the exact action before running it.';
                by('request').placeholder='Could you put Late show in the caption field?';
            }""")
        self.page.bring_to_front()
        self.refresh()
        if voice_models is not None:
            from native.web_control.voice_review import SpokenReview

            self.voice = SpokenReview(self, voice_models)
            self.page.evaluate(
                """by('choose').hidden=false; by('help').textContent += ' For voice, say “Show the …” and name a visible button. Check the green outline before running.'"""
            )

    def eval_app(self, expr):
        result = self.cdp.send(
            "Runtime.evaluate",
            {"expression": expr, "contextId": self.world, "returnByValue": True},
        )
        if "exceptionDetails" in result:
            message = (
                result["exceptionDetails"]
                .get("exception", {})
                .get("description", "App refused this action.")
            )
            raise ValueError(message.split("\n")[0].removeprefix("Error: "))
        return result["result"].get("value")

    def app(self, op, step=None, before=None):
        return self.eval_app(
            "glide("
            + json.dumps({"op": op, "step": step, "before": before}, ensure_ascii=True)
            + ")"
        )

    def refresh(self):
        rows = self.app("snapshot")["rows"]
        labels = " · ".join(
            r["kind"]
            + " “"
            + r["label"]
            + "”"
            + (" (" + ", ".join(r["options"]) + ")" if r["options"] else "")
            for r in rows
        )
        self.page.evaluate(
            "s=>by('available').textContent='Visible controls: '+(s||'none')", labels
        )

    def guard(self):
        if not self.page.evaluate(
            "g=>generation===g && armed && document.hasFocus() && !document.hidden",
            self.generation,
        ):
            raise ValueError("Review expired or window lost focus.")

    def prepare(self, steps, generation, planned_state=None):
        self.steps = steps
        step = steps[0]
        self.app("arm")
        self.before = self.app("resolve", step)
        if planned_state is not None and planned_state != self.before:
            raise ValueError("Application changed while planning. Review again.")
        self.generation = self.page.evaluate(
            """([kind,label,value,expect,count,expectedGeneration])=>{
            if(generation!==expectedGeneration)throw Error('Review cancelled.');
            if(!document.hasFocus()||document.hidden)throw Error('Focus this window first.');
            planning=false; armed=true; enableRun(generation);
            by('review').textContent='Review '+kind+' “'+label+'”'+(value?' with “'+value+'”':'')+(expect?' and see “'+expect+'”':'')+'. '+count+' step(s) remaining.';
            const reviewGeneration=generation;
            setTimeout(()=>{if(armed && generation===reviewGeneration)cancel('Review expired. Review again.')},45000);
            return generation;}""",
            [
                step["kind"],
                step["label"],
                step["value"],
                step["expect"],
                len(steps),
                generation,
            ],
        )

    def execute(self):
        self.guard()
        step = self.steps[0]
        self.app("act", step, self.before)
        until = time.monotonic() + 1.25
        while True:
            self.guard()
            after = self.app("snapshot")
            if step["kind"] == "click":
                ok = (
                    self.app("seen", step)
                    if step["expect"]
                    else after["rows"] != self.before["rows"]
                )
            else:
                ok = self.app("check", step)
            if ok:
                break
            if time.monotonic() >= until:
                raise ValueError(
                    "No observable result. Step may have run. Sequence stopped."
                )
            self.page.wait_for_timeout(40)
        self.guard()
        next_generation = self.page.evaluate("cancel('Verified step.');generation")
        self.refresh()
        if len(self.steps) > 1:
            self.prepare(self.steps[1:], next_generation)
        else:
            self.steps = []
            self.page.evaluate(
                "by('review').textContent='Completed. Each step had an observed result.'"
            )

    def tick(self):
        action, generation, index = self.page.evaluate(
            "()=>{const t=task,i=choiceIndex; task='';choiceIndex=null;return [t,generation,i]}"
        )
        try:
            if self.voice:
                if action == "speak":
                    manual, extended = self.page.evaluate("g=>voice.timing(g)", generation)
                    self.voice.start(generation, manual=manual, extended_pauses=extended)
                elif action == "choices":
                    self.voice.open_choices(generation)
                elif action == "pick":
                    self.voice.pick(generation, index)
                self.voice.tick(generation)
            if action == "prepare":
                request = self.page.locator("#request").input_value()
                try:
                    steps = parse(request)
                except ValueError:
                    if '"' in request or len(request) > 2000:
                        raise
                    if self.voice and self.voice.typed_locator(generation, request):
                        return action
                    if not self.planner:
                        raise
                    state = self.app("snapshot")
                    steps = self.planner.plan(request, state["rows"])
                    self.prepare(steps, generation, state)
                else:
                    self.prepare(steps, generation)
            if action == "run":
                self.execute()
                if self.voice:
                    self.voice.clear()
        except (ValueError, BrowserError) as error:
            self.steps = []
            message = str(error).split("\n")[0]
            if self.voice:
                self.voice.clear()
            if action == "prepare" or self.voice:
                self.page.evaluate(
                    "([g,s])=>{if(generation===g)cancel(s)}", [generation, message]
                )
            else:
                self.page.evaluate("s=>cancel(s)", message)
        return action


def launch(playwright, args):
    options = {
        "headless": args.headless,
        "args": [
            "--disable-background-networking",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--proxy-server=http://127.0.0.1:9",
            "--proxy-bypass-list=<-loopback>",
        ],
    }
    if args.edge:
        options["channel"] = "msedge"
    return playwright.chromium.launch(**options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--file")
    group.add_argument("--url")
    group.add_argument(
        "--voice-demo", action="store_true", help="Open the offline practice journal"
    )
    group.add_argument(
        "--verify-voice",
        action="store_true",
        help="Replay generated voice in the offline practice journal",
    )
    group.add_argument(
        "--attended-voice",
        action="store_true",
        help="Run one locally enabled practice attempt",
    )
    parser.add_argument(
        "--direct-cue",
        action="store_true",
        help="Use a short single-target practice prompt",
    )
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--question-model", type=Path)
    parser.add_argument(
        "--review-parakeet",
        type=Path,
        help="Also check completed speech with a local Parakeet model directory",
    )
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--verify-model", action="store_true", help="Include live GGUF review checks"
    )
    parser.add_argument("--edge", action="store_true")
    parser.add_argument(
        "--model", help="Pinned local Qwen GGUF for natural language review"
    )
    parser.add_argument(
        "--planner-python", help="Python executable containing llama-cpp-python"
    )
    parser.add_argument(
        "--request", help="Prefill the visible review window with this instruction"
    )
    args = parser.parse_args()
    if args.direct_cue and not args.attended_voice:
        parser.error("--direct-cue requires --attended-voice")
    voice_models = None
    if (
        args.speech_model
        or args.question_model
        or args.review_parakeet
        or args.verify_voice
        or args.voice_demo
        or args.attended_voice
    ):
        if (
            not args.speech_model
            or not args.question_model
            or args.verify
            or args.verify_model
        ):
            parser.error(
                "Voice requires --speech-model and --question-model, separate from --verify"
            )
        if args.headless and not args.verify_voice:
            parser.error("Use a visible window for voice.")
        from native.web_control.voice_review import load_models

        voice_models = load_models(
            args.speech_model, args.question_model, review_parakeet=args.review_parakeet
        )
        if args.voice_demo:
            args.file = str(HERE / "desk.html")
    if args.verify_model:
        args.verify = True
        if not args.model:
            parser.error("--verify-model requires --model")
    if args.planner_python and not args.model:
        parser.error("--planner-python requires --model")
    if args.request and args.verify:
        parser.error("Use --request with an interactive window")
    planner = (
        Planner(args.model, args.planner_python)
        if args.model and (not args.verify or args.verify_model)
        else None
    )
    if not (args.verify or args.verify_voice or args.attended_voice):
        if args.headless:
            parser.error("Use a visible window to review steps.")
        if not args.file and not args.url:
            from tkinter import Tk, filedialog

            picker = Tk()
            picker.withdraw()
            try:
                args.file = filedialog.askopenfilename(
                    parent=picker,
                    title="Choose a standalone offline HTML app",
                    filetypes=[("HTML files", "*.html *.htm")],
                )
            finally:
                picker.destroy()
            if not args.file:
                return
        data, name = load_target(args.file, args.url)
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            if args.verify_voice or args.attended_voice:
                from native.web_control.voice_check import check

                session = Session(
                    browser,
                    (HERE / "desk.html").read_bytes(),
                    "Practice journal",
                    voice_models=voice_models,
                )
                print(
                    json.dumps(
                        check(
                            session,
                            attended=args.attended_voice,
                            direct=args.direct_cue,
                        ),
                        indent=2,
                    )
                )
            elif args.verify:
                if __package__:
                    from .verify import verify
                else:
                    from verify import verify
                print(
                    json.dumps(
                        verify(browser, headed=not args.headless, planner=planner),
                        indent=2,
                    )
                )
            else:
                session = Session(
                    browser, data, name, planner, voice_models=voice_models
                )
                if args.request:
                    session.page.locator("#request").fill(args.request)
                while not session.page.is_closed():
                    session.tick()
                    session.page.wait_for_timeout(60)
        finally:
            browser.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, BrowserError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
