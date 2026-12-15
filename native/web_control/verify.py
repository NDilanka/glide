"""Exercise the same browser controls and review buttons used interactively."""

import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if __package__:
    from .driver import Session, load_target
else:
    from driver import Session, load_target


def verify(browser, headed=False):
    html = b"""<!doctype html><button onclick="this.hidden=true; settings.hidden=false">Open preferences</button>
    <section id=settings hidden><label>Window tint <select><option>Amber<option>Plum</select></label>
    <label>Caption <input></label><button type=button onclick="statusLine.textContent='Recorded'">Record</button>
    <output id=statusLine></output></section><button>Duplicate</button><button>Duplicate</button>
    <input aria-label=Password type=password><input type=file aria-label=Upload>
    <form><button>Submit</button></form><a href="https://example.invalid/">Leave</a>"""
    checks = []

    def review(s, instruction):
        s.page.locator("#request").fill(instruction)
        s.page.locator("#prepare").click()
        s.tick()

    def run(s):
        s.page.locator("#run").click()
        s.tick()

    def status(s):
        return s.page.locator("#review").inner_text()

    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "unseen-app.html"
        path.write_bytes(html)
        s = Session(browser, *load_target(path))
        try:
            review(
                s,
                'click "Open preferences" then select "Plum" from "Window tint" then fill "Caption" with "Late show" then click "Record" and see "Recorded"',
            )
            for _ in range(4):
                assert s.page.locator("#run").is_enabled(), status(s)
                run(s)
            frame = s.page.frames[-1]
            assert frame.locator("select").input_value() == "Plum"
            assert frame.get_by_label("Caption").input_value() == "Late show"
            assert frame.locator(
                "output"
            ).inner_text() == "Recorded" and "Completed" in status(s)
            checks.append(
                "four independently reviewed steps discover dynamically revealed controls"
            )
            review(s, 'click "Duplicate"')
            assert "Ambiguous" in status(s)
            checks.append("ambiguous visible labels refused")
            review(s, 'fill "Caption" with "Changed"')
            frame.get_by_label("Caption").evaluate(
                "e=>e.replaceWith(e.cloneNode(true))"
            )
            run(s)
            assert "Application changed" in status(s)
            checks.append("replaced target invalidates approval")
            review(s, 'fill "Caption" with "Changed"')
            s.page.keyboard.press("Escape")
            assert s.page.locator("#run").is_disabled()
            review(s, 'fill "Caption" with "Changed"')
            frame.get_by_label("Caption").click()
            s.page.wait_for_timeout(60)
            assert s.page.locator("#run").is_disabled()
            checks.append("Escape and manual application input cancel review")
            review(s, 'click "Record" then fill "Caption" with "Unexpected"')
            run(s)
            assert (
                "No observable result" in status(s)
                and s.page.locator("#run").is_disabled()
            )
            assert frame.get_by_label("Caption").input_value() != "Unexpected"
            checks.append(
                "unchanged click result stops the sequence before the next field"
            )
            if headed:
                review(s, 'fill "Caption" with "Changed"')
                other = browser.new_page()
                try:
                    other.bring_to_front()
                    s.page.wait_for_function("!armed", timeout=2000)
                    assert s.page.locator("#run").is_disabled()
                    checks.append(
                        "moving foreground focus to a second window cancels approval"
                    )
                finally:
                    other.context.close()
                    s.page.bring_to_front()
            offered = [r["label"] for r in s.app("snapshot")["rows"]]
            assert not set(offered) & {"Password", "Upload", "Submit", "Leave"}
            checks.append(
                "credential fields, file selection, submission and links excluded"
            )
        finally:
            s.context.close()
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                f'<label>Details<input></label><script>fetch("http://127.0.0.1:{self.server.server_port}/side-effect")</script>'.encode()
            )

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        s = Session(
            browser, *load_target(url=f"http://127.0.0.1:{server.server_port}/app")
        )
        try:
            review(s, 'fill "Details" with "Reviewed"')
            run(s)
            assert "Completed" in status(s) and requests == ["/app"]
            checks.append("loopback document fetched once and copied offline")
        finally:
            s.context.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    external = Path("/usr/share/xpra/www/connect.html")
    if external.is_file():
        s = Session(browser, *load_target(external))
        try:
            review(s, 'fill "Port" with "2480"')
            assert s.page.locator("#run").is_enabled(), status(s)
            run(s)
            assert s.page.frames[-1].locator(
                "#port"
            ).input_value() == "2480" and "Completed" in status(s)
            checks.append(
                "filled Port in the installed third-party Xpra connection form offline"
            )
        finally:
            s.context.close()
    return {"passed": True, "browser_version": browser.version, "checks": checks}
