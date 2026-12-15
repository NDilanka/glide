"""Create a fresh hidden document and independently inspect the DOCX package."""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from .lo import OfficeError, _check_stop, _read_back


def run_word(text, stop, destination):
    report = {
        "app": "writer",
        "backend": "Microsoft Word COM",
        "errors": [],
        "verified": False,
    }
    if (
        not isinstance(text, str)
        or not text.strip()
        or not text.isprintable()
        or len(text) > 480
    ):
        report["errors"].append("Provide one short line of plain text.")
        return report
    try:
        _check_stop(stop)
        with tempfile.TemporaryDirectory(prefix="glide-word-") as folder:
            path = Path(folder)
            (path / "request.json").write_text(
                json.dumps({"text": text}), encoding="utf-8"
            )
            doc = path / "writer.docx"
            script = Path(__file__).with_name("word.ps1")
            with subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(script),
                ],
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ) as proc:
                deadline = time.monotonic() + 55
                while proc.poll() is None:
                    if stop.is_set() or time.monotonic() >= deadline:
                        (path / "cancel").touch()
                    if time.monotonic() > deadline + 8:
                        proc.kill()
                        proc.wait()
                        raise OfficeError("Word timed out. No file published.")
                    time.sleep(0.05)
                _check_stop(stop)
                if proc.returncode != 0:
                    message = proc.stderr.read(4096).decode(errors="replace")
                    if "already running" in message:
                        raise OfficeError(
                            "Word is already open. This operation needs a separate Word session."
                        )
                    raise OfficeError(
                        "Word did not create a new document. Check Word availability and local script policy."
                    )
            readback = _read_back(doc, "writer", text)
            if destination is not None:
                _check_stop(stop)
                destination.mkdir()
                final = destination / "writer.docx"
                # Windows rename never replaces a preexisting destination.
                try:
                    _check_stop(stop)
                    os.rename(doc, final)
                except (OfficeError, OSError):
                    if not any(destination.iterdir()):
                        destination.rmdir()
                    raise
                report["artifact"] = str(final)
            report.update(verified=True, readback=readback)
    except (OfficeError, OSError, ParseError, BadZipFile, KeyError) as exc:
        report["errors"].append(
            str(exc)
            if isinstance(exc, OfficeError)
            else "Could not verify the Word file."
        )
    return report
