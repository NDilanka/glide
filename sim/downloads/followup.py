"""A separate, cancellable Writer review for the last verified practice file."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event

from . import document
from .supervisor import MAX_BYTES, Artifact, Proposal, _present


@dataclass(frozen=True, slots=True)
class Draft:
    generation: int
    source: Proposal
    title: str
    body: str

    @property
    def filename(self):
        return self.source.artifact.key + ".docx"

    def binding(self):
        return {
            "g": self.generation,
            "key": self.source.artifact.key,
            "folder": self.source.destination,
        }


class WriterReview:
    """One document at a time. The renderer has no publication capability."""

    def __init__(self, supervisor, *, portable=False):
        self.supervisor = supervisor
        self.portable = portable
        self._pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="glide-writer"
        )
        self.source = None
        self.draft = None
        self._job = None
        self._stop = Event()
        self.published = 0

    def cancel(self):
        self._stop.set()
        if self._job:
            self._job.cancel()
            self._job = None
        self.draft = None

    def close(self):
        self.cancel()
        self._pool.shutdown(wait=True, cancel_futures=True)

    def remember(self, proposal):
        self.source = proposal if self.supervisor.still_saved(proposal) else None
        return self.source is not None

    def _saved_source(self, page):
        if self.source is not None and not self.supervisor.still_saved(self.source):
            self.source = None
            page.evaluate("forgetSource()")
        return self.source is not None

    def _current(self, page, state, rows):
        return (
            self._saved_source(page)
            and state["selected"] == self.source.artifact.key
            and state["folder"] == self.source.destination
            and _present(self.source.artifact, rows)
        )

    def _check(self, page, state, rows):
        draft = self.draft
        if (
            draft is None
            or draft.source is not self.source
            or state["g"] != draft.generation
            or not self._current(page, state, rows)
            or document.preview(draft.source.artifact) != (draft.title, draft.body)
        ):
            raise ValueError("Source changed. Document cancelled.")
        return draft

    def tick(self, page, state, rows, observe):
        task = state["task"]
        if task in {"prepare", "speak"} or (
            self.source and state["folder"] != self.source.destination
        ):
            self.source = None
        if task == "prepareDocument":
            if self.draft or not self._current(page, state, rows):
                raise ValueError("Save a new sample here before creating a document.")
            draft = Draft(
                state["g"], self.source, *document.preview(self.source.artifact)
            )
            if not page.evaluate(
                "reviewDocument",
                {
                    **draft.binding(),
                    "file": draft.filename,
                    "title": draft.title,
                    "body": draft.body,
                },
            ):
                raise ValueError("Review cancelled.")
            self.draft = draft
        elif task == "createDocument":
            draft = self._check(page, state, rows)
            if self._job or not page.evaluate("startDocument", draft.binding()):
                raise ValueError("Document approval expired.")
            self._stop = Event()
            self._job = self._pool.submit(
                document.render_portable if self.portable else document.render,
                draft.source.artifact,
                self._stop,
            )
        elif self._job and self._job.done():
            draft = self._check(page, state, rows)
            try:
                payload = self._job.result()
            except Exception:  # noqa: BLE001 - never forward application diagnostics
                raise ValueError(
                    "Could not verify the document. No document saved."
                ) from None
            if (
                self._stop.is_set()
                or type(payload) is not bytes
                or not 0 < len(payload) <= MAX_BYTES
            ):
                raise ValueError("Document cancelled.")
            # The original review bound the text, style, filename and folder.
            # Writer adds variable ZIP metadata, so bind the verified bytes now.
            output = Artifact(
                draft.source.artifact.key,
                draft.title,
                draft.filename,
                hashlib.sha256(payload).hexdigest(),
                len(payload),
            )
            snapshot = page.evaluate("claimDocument", draft.binding())
            if snapshot is None:
                raise ValueError("Document request changed.")
            ok = False
            try:
                if self._current(page, state, observe(snapshot)):
                    proposal = self.supervisor.propose(output, draft.source.destination)
                    ok = self.supervisor.approve(
                        proposal, (output,)
                    ) and self.supervisor.publish(
                        proposal,
                        output.filename,
                        payload,
                        (output,),
                        from_saved=draft.source,
                    )
                if ok:
                    self.published += 1
                    self.source = None
                else:
                    self._saved_source(page)
            except (OSError, TypeError, ValueError):
                # A malformed final observation or a filesystem refusal ends this approval.
                pass
            finally:
                # A successful claim locked the browser against ordinary cancel().
                self.cancel()
                page.evaluate("settledDocument", {"g": draft.generation, "ok": ok})
