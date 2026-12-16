"""Run an offline, supersedable download in an isolated Chromium or Edge window."""

import argparse
import base64
from collections import deque
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from native.web_control.driver import launch

from .catalog import CATALOG, FILES, document_request, unique
from .guidance import interpret
from .supervisor import Supervisor

HERE = Path(__file__).resolve().parent
ORIGIN = "https://downloads.glide.invalid/"
POLICY = (
    "default-src 'none'; script-src 'unsafe-inline' blob:; "
    "worker-src blob:; style-src 'unsafe-inline'; base-uri 'none'; "
    "form-action 'none'; object-src 'none'"
)


def observed(items, catalog=CATALOG):
    """Bind a displayed name and filename to a known artifact, ignoring row order."""
    rows = []
    for key, label, filename in items:
        matching = [
            r for r in catalog if (r.key, r.label, r.filename) == (key, label, filename)
        ]
        if len(matching) != 1:
            return ()
        rows.append(matching[0])
    return tuple(rows)


class VoiceSelection:
    """One opt-in locator selects a draft. Only the Save control can approve it."""

    def __init__(self, page, models):
        from duplex.review_stream import ManualReviewStream, ReviewStream
        from duplex.steering import Steering

        self.page = page
        self.manual = False
        self.extended_pauses = False
        self.stream = Steering(
            lambda: (ManualReviewStream if self.manual else ReviewStream)(
                *models, consent=True, extended_pauses=self.extended_pauses
            )
        )
        self.active = None
        self.name = ""
        self.events = set()

    def cancel(self):
        self.stream.stop()
        self.active = None
        self.name = ""

    def begin(self, generation, rows):
        from duplex.stream_types import Scene

        self.cancel()
        self.manual, self.extended_pauses = self.page.evaluate("g=>voice.timing(g)", generation)
        self.sealed = False
        self.events.clear()
        self.active = generation
        self.labels = tuple(sorted(row.label for row in rows))
        self.stream.begin(
            Scene(generation, b"practice file names", self.labels), consent=True
        )

    def tick(self, generation, rows):
        if self.active is None:
            return None
        if self.active != generation or self.labels != tuple(
            sorted(r.label for r in rows)
        ):
            raise ValueError("Available files changed. Try again.")
        packets = self.page.evaluate("g=>voice.drain(g)", generation)
        if packets is None:
            raise ValueError("Voice request stopped.")
        for sequence, encoded in packets:
            if encoded is None:
                if not self.manual or not self.stream.finish_input(
                    generation, sequence
                ):
                    raise ValueError("Could not finish the request.")
                self.sealed = True
            elif not self.stream.send(
                generation, sequence, base64.b64decode(encoded, validate=True)
            ):
                raise ValueError("Audio interrupted. Try again.")
        ended = False
        for update in self.stream.poll():
            if update.revision != generation:
                continue
            if ended:
                raise ValueError("Speech changed. Try again.")
            kind = update.kind
            self.events.add(kind)
            if kind in ("speech", "preview", "clear"):
                self.name = ""
                row = unique(update.text, rows) if kind == "preview" else None
                self.page.evaluate("key=>mark(key,'possible')", row.key if row else "")
            if kind == "ready":
                self.page.evaluate("g=>voice.ready(g)", generation)
            elif kind == "final":
                if self.manual and not self.sealed:
                    raise ValueError("Finish speaking to review.")
                self.name = update.text
            elif kind == "end":
                ended = True
            elif kind not in {"speech", "preview", "clear", "partial"}:
                raise ValueError("No confirmed file. Try again or type the name.")
        if ended:
            row = unique(self.name, rows)
            if not row or not self.stream.finish_if_current(generation, self.name):
                raise ValueError("No confirmed file. Try again or type the name.")
            self.active = None
            return row
        return None


class Session:
    """Keep private browser downloads separate from approved file delivery."""

    def __init__(
        self,
        browser,
        destinations,
        *,
        models=None,
        reorder=True,
        delay=2000,
        temporary=True,
        documents=False,
        portable=False,
        sources=None,
        search=None,
    ):
        self.sources = sources
        self.search = search
        self.catalog = CATALOG if sources is None else sources.rows
        voice_unavailable = False
        if models and sources is not None:
            from duplex.steering import Steering

            # Never silently drop a label. It could be the file the user names.
            if any(len(row.label) > Steering.MAX_LABEL_CHARACTERS for row in self.catalog):
                voice_unavailable = True
                models = None
        self.supervisor = Supervisor(destinations, sources=sources)
        self.writer = None
        if documents and sources is None:
            from .document import available
            from .followup import WriterReview

            self.writer = WriterReview(
                self.supervisor, portable=portable or not available()
            )
        self.delay = delay
        self.proposal = None
        self.highlight = None
        self.blob = None
        self.completed = deque()
        self.pending = None
        self.discarded = 0
        self.saved = 0
        self.delivered = 0
        self.generation = -1
        self.context = browser.new_context(
            accept_downloads=sources is None,
            service_workers="block",
            offline=True,
            viewport={"width": 1100, "height": 820},
        )
        self.page = self.context.new_page()
        self.page.set_default_timeout(4000)
        self.page.on("download", self.completed.append)
        self.context.on("page", lambda p: p.close() if p != self.page else None)
        self.context.route_web_socket("**/*", lambda socket: socket.close())
        html = (HERE / "desk.html").read_text(encoding="utf8")
        code = (HERE / "desk.js").read_text(encoding="utf8")
        if models:
            code += "\n" + (
                HERE.parents[1] / "native" / "web_control" / "voice.js"
            ).read_text(encoding="utf8")
        data = html.replace("</html>", "<script>" + code + "</script></html>")
        served = False

        def route(request):
            nonlocal served
            if (
                not served
                and request.request.url == ORIGIN
                and request.request.method == "GET"
                and request.request.frame == self.page.main_frame
            ):
                served = True
                request.fulfill(
                    body=data,
                    headers={
                        "Content-Type": "text/html; charset=utf-8",
                        "Content-Security-Policy": POLICY,
                        "Permissions-Policy": "microphone="
                        + ("(self)" if models else "()")
                        + ", camera=(), display-capture=()",
                        "Referrer-Policy": "no-referrer",
                    },
                )
            else:
                request.abort()

        self.context.route("**/*", route)
        self.page.goto(ORIGIN)
        self.voice = VoiceSelection(self.page, models) if models else None
        self.page.evaluate(
            "setup",
            {
                "catalog": [
                    {
                        "key": row.key,
                        "label": row.label,
                        "filename": row.filename,
                        "size": row.size,
                    }
                    for row in self.catalog
                ],
                "localFiles": sources is not None,
                "folders": [
                    (key, key if temporary else str(value))
                    for key, value in destinations.items()
                ],
                "note": (
                    "Temporary copies disappear when this window closes."
                    if temporary
                    else "Saved files stay in your chosen folder after you close Glide."
                ),
                "reorder": reorder,
                "voiceEnabled": bool(models),
                "voiceUnavailable": voice_unavailable,
                "searchEnabled": self.search is not None,
                "documentEnabled": self.writer is not None,
                "portable": bool(self.writer and self.writer.portable),
            },
        )

    def _retire(self):
        self.supervisor.cancel()
        if self.search:
            self.search.cancel()
        if self.writer:
            self.writer.cancel()
        self.proposal = self.blob = self.pending = None
        self.highlight = None
        if self.voice:
            self.voice.cancel()

    def _cancel(self, reason):
        self._retire()
        self.page.evaluate(
            "([g,reason])=>{if(g===generation)cancel(reason)}",
            [self.generation, reason],
        )

    def _guide(self, row, folder, *, suggested=False):
        if self.sources is not None and not self.sources.unchanged(row):
            self._cancel("The original file changed. Choose your files again.")
            return
        deadline = monotonic() + 45
        if self.page.evaluate(
            "guideFile",
            {
                "g": self.generation,
                "key": row.key,
                "label": row.label,
                "file": row.filename,
                "suggested": suggested,
            },
        ):
            self.highlight = row, folder, deadline
        else:
            self._cancel("File changed. Ask again.")

    def _propose(self, row, folder, *, spoken, followed=False):
        if not row:
            self._cancel("Name one available file. Use Save followed by the file name.")
            return
        if self.sources is not None and not self.sources.unchanged(row):
            self._cancel("The original file changed. Choose your files again.")
            return
        self.proposal = self.supervisor.propose(row, folder)
        if not self.page.evaluate(
            "reviewFile",
            {
                "g": self.generation,
                "key": row.key,
                "file": row.filename,
                "spoken": spoken,
                "followed": followed,
            },
        ):
            self._cancel("File changed. Review again.")

    def _approve(self, rows, state):
        proposal = self.proposal
        if (
            not proposal
            or state["selected"] != proposal.artifact.key
            or state["folder"] != proposal.destination
            or not self.supervisor.approve(proposal, rows)
        ):
            self._cancel("Request changed. Review again.")
            return
        row = proposal.artifact
        if self.sources is not None:
            # Names are visible, but selected originals never enter the browser.
            # Copy only from the host's own selection after a real approval.
            try:
                data = self.sources.read(row)
            except (OSError, ValueError):
                self._cancel("The original file changed. No copy saved.")
                return
            if not self.page.evaluate(
                "holdCopy", {"g": self.generation, "key": row.key, "delay": self.delay}
            ):
                self._cancel("Request changed. No copy saved.")
                return
            self.pending = (row.filename, data)
            return
        self.blob = self.page.evaluate(
            "download",
            {
                "g": self.generation,
                "key": row.key,
                "name": row.filename,
                "body": FILES[row.key].decode("utf8"),
                "delay": self.delay,
            },
        )
        if not self.blob:
            self._cancel("File no longer available.")

    def _receive(self):
        while self.completed:
            download = self.completed.popleft()
            self.delivered += 1
            if self.sources is not None:
                # This mode has downloads disabled in the browser context.
                self._cancel("Unexpected download. No copy saved.")
                continue
            try:
                # Even a re-request for the exact same file gets a different
                # browser blob. File names alone do not identify a delivery.
                if (
                    not self.blob
                    or self.blob != download.url
                    or self.pending is not None
                ):
                    self.discarded += 1
                    continue
                path = download.path()
                if not path or path.stat().st_size != self.proposal.artifact.size:
                    self._cancel("Download failed verification.")
                    continue
                self.pending = (download.suggested_filename, path.read_bytes())
            finally:
                download.delete()

    def _publish(self):
        proposal = self.proposal
        snapshot = self.page.evaluate(
            "claim",
            {
                "g": self.generation,
                "key": proposal.artifact.key,
            },
        )
        if not snapshot:
            self._cancel("Request changed. No file saved.")
            return
        ok = self.supervisor.publish(
            proposal, *self.pending, observed(snapshot, self.catalog)
        )
        self.saved += int(ok)
        self._retire()
        remembered = bool(ok and self.writer and self.writer.remember(proposal))
        self.page.evaluate(
            "settled",
            {"g": self.generation, "ok": ok, "canMakeDocument": remembered},
        )

    def tick(self):
        state = self.page.evaluate("poll()")
        if state["task"] == "route":
            state = self.page.evaluate(
                "routeRequest",
                {
                    "g": state["g"],
                    "text": state["text"],
                    "documentFollowup": document_request(state["text"]),
                },
            )
            if not state:
                self._retire()
                return
        reference = None
        if self.highlight and state["task"] == "prepare":
            item, folder, deadline = self.highlight
            if (
                state.get("reference") == [self.generation, item.key]
                and state["g"] == self.generation + 1
                and folder == state["folder"]
                and monotonic() < deadline
            ):
                reference = item
        if self.generation != state["g"]:
            self._retire()
            self.generation = state["g"]
        rows = observed(state["rows"], self.catalog)
        if self.search:
            try:
                row = self.search.tick(state, rows)
                if row:
                    self._guide(row, state["folder"], suggested=True)
                    return
            except ValueError as exc:
                self._cancel(str(exc))
                return
        if self.writer:
            try:
                self.writer.tick(self.page, state, rows, observed)
            except ValueError as exc:
                self._cancel(str(exc))
                return
        if state["task"] == "pick" and self.sources is not None:
            chosen = [row for row in rows if row.key == state["selected"]]
            self._propose(
                chosen[0] if len(chosen) == 1 else None, state["folder"], spoken=False
            )
        elif state["task"] == "prepare":
            kind, row = interpret(state["text"], rows, reference)
            if kind == "highlight":
                self._guide(row, state["folder"])
            else:
                self._propose(
                    row, state["folder"], spoken=False, followed=row is not None and row is reference
                )
        elif state["task"] == "save":
            self._approve(rows, state)
        if self.voice:
            try:
                if state["task"] == "speak":
                    self.voice.begin(self.generation, rows)
                row = self.voice.tick(self.generation, rows)
                if row:
                    self._propose(row, state["folder"], spoken=True)
            except ValueError as exc:
                self._cancel(str(exc))
        self._receive()
        if state["ready"] and self.proposal and self.pending:
            self._publish()

    def close(self):
        self._retire()
        if self.search:
            self.search.close()
        if self.writer:
            self.writer.close()
        if self.voice:
            self.voice.stream.close()
            self.voice.stream.wait_closed()
        self.context.close()


def choose_files():
    """Ask for the precise originals and destination in native, local dialogs."""
    import tkinter as tk
    from tkinter import filedialog, messagebox

    from .source import SourceSet

    root = tk.Tk()
    root.withdraw()
    try:
        # Native filters on Linux are case-sensitive. Enumerated extensions
        # also work in Windows dialogs, which use a different glob syntax.
        extensions = tuple(
            "*." + "".join(letters)
            for suffix in ("txt", "md")
            for letters in product(*[(c, c.upper()) for c in suffix])
        )
        paths = filedialog.askopenfilenames(
            parent=root,
            title="Choose up to 12 small text or Markdown files to copy",
            filetypes=[("Plain text and Markdown", extensions)],
        )
        if not paths:
            return None
        folder = filedialog.askdirectory(
            parent=root,
            title="Choose the destination for approved copies",
            mustexist=True,
        )
        if not folder:
            return None
        try:
            return SourceSet([Path(path) for path in paths]), Path(folder)
        except (OSError, ValueError):
            messagebox.showerror(
                "Glide could not use that selection",
                "Choose up to 12 distinct UTF-8 .txt or .md files. Use short, unique "
                "names with letters, numbers, spaces, dashes or underscores. "
                "Files must be local, 1 byte to 256 KiB each and not linked.",
                parent=root,
            )
            return None
    finally:
        root.destroy()


def main():
    from playwright.sync_api import Error, sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--description-model", type=Path, help="Pinned local planner GGUF for file name suggestions")
    parser.add_argument("--planner-python", type=Path)
    parser.add_argument(
        "--portable-documents",
        action="store_true",
        help="Build DOCX files in memory even if LibreOffice Writer is available.",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        help="Optional existing local output directory. Defaults to temporary practice folders.",
    )
    parser.add_argument(
        "--source-file",
        type=Path,
        action="append",
        help="Select a small UTF-8 .txt or .md file to copy. Repeat for up to 12 files.",
    )
    parser.add_argument(
        "--choose-files",
        action="store_true",
        help="Choose the originals and destination using native dialogs.",
    )
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--question-model", type=Path)
    parser.add_argument("--review-parakeet", type=Path)
    args = parser.parse_args()
    if bool(args.planner_python) != bool(args.description_model):
        parser.error("Provide the description model and planner Python together.")
    search = None
    if args.description_model:
        from .search import Search
        search = Search(args.planner_python.expanduser().absolute(), args.description_model.expanduser().absolute())
    args.headless = False
    sources = None
    if args.choose_files:
        if args.source_file or args.folder or args.portable_documents:
            parser.error("Use the picker by itself to choose the files and folder.")
        chosen = choose_files()
        if chosen is None:
            return
        sources, args.folder = chosen
    elif args.source_file:
        from .source import SourceSet

        if args.portable_documents:
            parser.error("Document conversion is limited to generated practice files.")
        try:
            sources = SourceSet(args.source_file)
        except (OSError, ValueError):
            parser.error(
                "Choose 1–12 distinct regular UTF-8 .txt or .md files up to 256 KiB each."
            )
    if bool(args.speech_model) != bool(args.question_model) or (
        args.review_parakeet and not args.speech_model
    ):
        parser.error("Supply both local models to enable voice selection.")
    models = None
    if args.speech_model:
        from native.web_control.voice_review import load_models

        models = load_models(
            args.speech_model, args.question_model, review_parakeet=args.review_parakeet
        )
    with TemporaryDirectory(prefix="glide-practice-") as tmp, sync_playwright() as pw:
        if args.folder:
            try:
                available = args.folder.is_dir()
            except OSError:
                available = False
            if not available:
                parser.error("Choose an existing output folder.")
            # Keep the path the user selected. Supervisor pins the resolved
            # directory separately and rechecks both names before saving.
            destinations = {"Selected": args.folder.absolute()}
        else:
            destinations = {name: Path(tmp) / name for name in ("Inbox", "Reports")}
            for directory in destinations.values():
                directory.mkdir()
        browser = launch(pw, args)
        try:
            try:
                session = Session(
                    browser,
                    destinations,
                    models=models,
                    temporary=not args.folder,
                    documents=True,
                    portable=args.portable_documents,
                    sources=sources,
                search=search,
                    reorder=sources is None,
                )
            except OSError:
                if args.folder is None:
                    raise
                parser.exit(
                    1,
                    "Could not start the session. Check that the selected "
                    "output folder is available and try again.\n",
                )
            try:
                while not session.page.is_closed():
                    session.tick()
                    session.page.wait_for_timeout(30)
            except Error:
                if not session.page.is_closed():
                    raise
            finally:
                session.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()
