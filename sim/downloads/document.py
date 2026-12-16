"""Convert a reviewed practice sample to verified Heading 1 DOCX bytes."""

import hashlib
import io
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from native.word_heading import read_back, validate_text

from . import catalog, portable_docx
from .supervisor import MAX_BYTES, Artifact

if sys.platform.startswith("linux"):
    from office.lo import run_office
else:
    run_office = None

_writer = Lock()


def available() -> bool:
    return sys.platform.startswith("linux") and bool(
        shutil.which("libreoffice") or shutil.which("soffice")
    )


def preview(artifact: Artifact) -> tuple[str, str]:
    """Return the title and body bound to one current, unmodified catalog entry."""
    if (
        type(artifact) is not Artifact
        or type(artifact.size) is not int
        or any(
            type(value) is not str
            for value in (
                artifact.key,
                artifact.label,
                artifact.filename,
                artifact.sha256,
            )
        )
    ):
        raise ValueError("Choose a practice file from the queue.")
    matching = [item for item in catalog.CATALOG if item.key == artifact.key]
    if len(matching) != 1 or matching[0] != artifact:
        raise ValueError("The selected practice file changed.")
    data = catalog.FILES.get(artifact.key)
    if (
        type(data) is not bytes
        or not 0 < len(data) == artifact.size <= MAX_BYTES
        or hashlib.sha256(data).hexdigest() != artifact.sha256
    ):
        raise ValueError("The practice file no longer matches its saved contents.")
    lines = data.decode("utf-8").split("\n")
    if len(lines) != 4 or lines[0] != artifact.label or lines[1] or lines[3]:
        raise ValueError("Expected one sample title and one body paragraph.")
    validate_text(lines[0], lines[2])
    return lines[0], lines[2]


def render_portable(artifact: Artifact, stop: Event) -> bytes:
    """Create the same approved sample locally without opening an Office app."""
    title, body = preview(artifact)
    payload = portable_docx.render(title, body, stop)
    if not 0 < len(payload) <= MAX_BYTES or preview(artifact) != (title, body):
        raise ValueError("The document request changed.")
    return payload


def render(artifact: Artifact, stop: Event) -> bytes:
    """Run one isolated Writer conversion and inspect the bytes before returning."""
    if not isinstance(stop, Event) or stop.is_set():
        raise ValueError("Document conversion stopped.")
    title, body = preview(artifact)
    if not available():
        raise ValueError("LibreOffice Writer is unavailable.")
    while not _writer.acquire(timeout=0.05):
        if stop.is_set():
            raise ValueError("Document conversion stopped.")
    try:
        if stop.is_set():
            raise ValueError("Document conversion stopped.")
        with TemporaryDirectory(prefix="glide-download-document-") as temp:
            output = Path(temp).resolve() / "result"
            expected = output / "writer.docx"
            result = run_office(
                {"verb": "heading", "title": title, "text": body},
                execute=True,
                stop=stop,
                output_dir=output,
            )
            if (
                stop.is_set()
                or result.get("verified") is not True
                or result.get("errors")
                or result.get("artifact") != str(expected)
                or result.get("readback") != {"title": title, "text": body, "level": 1}
                or output.is_symlink()
                or expected.is_symlink()
                or not expected.is_file()
            ):
                raise ValueError(
                    "Writer did not return the requested heading document."
                )
            with expected.open("rb") as stream:
                payload = stream.read(MAX_BYTES + 1)
            if not 0 < len(payload) <= MAX_BYTES:
                raise ValueError("The generated document has an invalid size.")
            read_back(io.BytesIO(payload), title, body, formatted=True)
        if stop.is_set() or preview(artifact) != (title, body):
            raise ValueError("The document request changed.")
        return payload
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 - normalize filesystem, Office and OOXML failures
        raise ValueError("Could not verify the generated document.") from None
    finally:
        _writer.release()
