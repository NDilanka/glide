"""Run a reviewed foreground Writer edit in a newly allocated private Xvfb."""

import argparse
import json
import re
import secrets
import signal
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from session import Refused, private_display, stop_child, writer

SEED = "Unreviewed draft"
TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
OFFICE_NS = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
CTRL, SHIFT = 0xffe3, 0xffe1


def make_document(path):
    mime = "application/vnd.oasis.opendocument.text"
    with ZipFile(path, "x") as archive:
        archive.writestr("mimetype", mime)
        archive.writestr("META-INF/manifest.xml",
                         '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                         f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                         '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')
        archive.writestr("content.xml", f'<office:document-content xmlns:office="{OFFICE_NS}" xmlns:text="{TEXT_NS}" office:version="1.2">'
                         f'<office:body><office:text><text:p>{SEED}</text:p></office:text></office:body></office:document-content>')


def readback(path):
    with ZipFile(path) as archive:
        tree = ET.fromstring(archive.read("content.xml"))
    return "\n".join("".join(p.itertext()) for p in tree.findall(f".//{{{OFFICE_NS}}}text/{{{TEXT_NS}}}p"))


def wait_saved(path, expected):
    deadline = time.monotonic() + 4
    actual = stable_stamp = None
    stable_since = time.monotonic()
    while time.monotonic() < deadline:
        try:
            actual = readback(path)
            stamp = file_stamp(path)
            if actual != expected or stamp != stable_stamp:
                stable_since = time.monotonic()
                stable_stamp = stamp
            elif time.monotonic() - stable_since >= .5:
                return actual
        except (BadZipFile, FileNotFoundError):
            pass
        time.sleep(.05)
    raise Refused(f"Saved ODT mismatch: {actual!r}")


def file_stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def check_text(text):
    if not re.fullmatch(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*[.]?", text) or len(text) > 100:
        raise Refused("Use 1–100 ASCII letters, digits and single spaces, with an optional final period")


class Supervisor:
    def __init__(self, display, process, window, doc, pace):
        self.display, self.process, self.window, self.doc = display, process, window, doc
        self.pace = pace
        self.stop = threading.Event()
        self.operator_stopped = False
        self.pending = None
        self.count = 0

    def stop_now(self):
        self.stop.set()

    def operator_stop(self, *_):
        self.operator_stopped = True
        self.stop_now()

    def check(self, stamp):
        d = self.display
        if self.operator_stopped or self.stop.is_set():
            raise Refused("Stopped")
        if (d.server.poll() is not None or self.process.poll() is not None or self.window not in d.children()
                or d.prop(self.window, "_NET_WM_PID") != self.process.pid
                or self.doc.name not in d.title(self.window) or "Writer" not in d.title(self.window)):
            raise Refused("Stale Writer identity")
        if d.focus_lost() or d.focused() != self.window:
            raise Refused("Writer focus lost")
        if file_stamp(self.doc) != stamp:
            raise Refused("Reviewed file changed")

    def review(self, text):
        if text is not None:
            check_text(text)
        self.pending = None
        self.stop.clear()
        self.display.focus_lost()  # Start a fresh observation interval.
        stamp = file_stamp(self.doc)
        self.check(stamp)
        token = secrets.token_hex(12)
        self.pending = (token, text, stamp)
        return token

    def dispatch(self, token):
        lease, self.pending = self.pending, None
        self.count = 0
        if not lease or token != lease[0]:
            raise Refused("Review is missing or consumed")
        _, text, stamp = lease
        chords = []
        if text is not None:
            chords.append([CTRL, ord("a")])
            for char in text:
                chords.append(([SHIFT] if char.isupper() else []) + [ord(char.lower())])
        chords.append([CTRL, ord("s")])
        d = self.display
        for chord in chords:
            if self.stop.wait(self.pace):
                raise Refused("Stopped")
            # On the private X server, focus and window identity cannot be changed
            # by another client between this check and the paired key transitions.
            d.x.XGrabServer(d.d)
            try:
                self.check(stamp)
                d.chord(chord)
                d.x.XSync(d.d, 0)
                self.count += 1
            finally:
                d.x.XUngrabServer(d.d)
                d.x.XSync(d.d, 0)


def qualify(s):
    if not __debug__:
        raise Refused("Verification requires Python assertions enabled")
    d, doc = s.display, s.doc
    def denied(token, reason):
        try:
            s.dispatch(token)
        except Refused as error:
            if str(error) != reason:
                raise
            return s.count
        raise AssertionError("Expected refusal: " + reason)

    token = s.review("Denied after stop")
    s.stop_now()
    assert denied(token, "Stopped") == 0
    assert readback(doc) == SEED

    token = s.review("Denied after focus loss")
    spare = d.x.XCreateSimpleWindow(d.d, d.root, 0, 0, 40, 40, 0, 0, 0)
    d.x.XMapWindow(d.d, spare)
    d.focus(spare)
    d.focus(s.window)
    assert denied(token, "Writer focus lost") == 0
    d.x.XDestroyWindow(d.d, spare)
    # Saving the actual Writer buffer independently of a refused edit verifies
    # that denial did not merely leave changes waiting in the application's RAM.
    s.dispatch(s.review(None))
    saved_initial = wait_saved(doc, SEED)

    text = "Reviewed draft"
    token = s.review(text)
    s.dispatch(token)
    positive_chords = s.count
    positive = wait_saved(doc, text)
    assert denied(token, "Review is missing or consumed") == 0

    # Independent stop producer observes progress, then cancels during typing.
    interrupted = "Partial review interrupted before save"
    token = s.review(interrupted)
    done = threading.Event()
    def stop_after_prefix():
        while not done.wait(.001):
            if s.count >= 4:
                s.stop_now()
                return
    s.count = 0
    monitor = threading.Thread(target=stop_after_prefix)
    monitor.start()
    try:
        chords = denied(token, "Stopped")
    finally:
        done.set()
        monitor.join()
    assert 2 <= chords <= len(interrupted)
    assert readback(doc) == positive
    prefix = interrupted[:chords-1]
    s.dispatch(s.review(None))
    observed_prefix = wait_saved(doc, prefix)
    token = s.review("Stale edit")
    replacement = doc.with_suffix(".new")
    make_document(replacement)
    replacement.replace(doc)
    assert denied(token, "Reviewed file changed") == 0
    assert readback(doc) == SEED
    token = s.review("Closed Writer")
    stop_child(s.process)
    assert denied(token, "Stale Writer identity") == 0
    assert readback(doc) == SEED
    return {"passed": True, "stale_process_denied_before_input": True, "initial_document": saved_initial, "reviewed_edit": positive,
            "positive_chords": positive_chords, "stale_file_denied_before_input": True,
            "revoked_before_input": True, "focus_loss_and_return_denied": True,
            "replay_denied": True, "independent_stop_saved_prefix": observed_prefix,
            "pre_stop_chords": chords, "saved_content_readback": "ODT content.xml"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--text", help="Review replacement text for a newly created disposable document")
    p.add_argument("--pace-ms", type=int, default=35)
    args = p.parse_args()
    if not 5 <= args.pace_ms <= 500:
        p.error("Choose a pace of 5–500 ms per chord")
    if args.text is not None:
        check_text(args.text)
    with tempfile.TemporaryDirectory(prefix="glide-writer-") as tmp:
        path = Path(tmp)
        doc = path / ("Review-" + secrets.token_hex(6) + ".odt")
        make_document(doc)
        with private_display(path) as display, writer(display, doc) as (proc, w):
            s = Supervisor(display, proc, w, doc, args.pace_ms / 1000)
            old = signal.getsignal(signal.SIGINT)
            try:
                if args.verify:
                    signal.signal(signal.SIGINT, s.operator_stop)
                    result = qualify(s)
                    result["writer_version"] = subprocess.check_output(
                        ["/usr/bin/libreoffice", "--version"], text=True, env=display.env, cwd=path).strip()
                else:
                    token = s.review(args.text)
                    print(f"New private Writer document: {SEED!r}\nReplace with: {args.text!r}\n"
                          "Ctrl+A, type the replacement, then Ctrl+S. Ctrl+C stops dispatch.")
                    if input("Type RUN to approve: ") != "RUN":
                        raise Refused("Review declined")
                    signal.signal(signal.SIGINT, s.operator_stop)
                    s.dispatch(token)
                    result = {"saved_document": wait_saved(doc, args.text)}
            finally:
                signal.signal(signal.SIGINT, old)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (Refused, EOFError, KeyboardInterrupt) as error:
        raise SystemExit(str(error) or "Review ended")
