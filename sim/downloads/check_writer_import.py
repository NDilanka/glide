"""Import six browser-approved, generated portable DOCX files with Linux Writer."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .catalog import CATALOG, FILES

_ODF = "urn:oasis:names:tc:opendocument:xmlns:"
OFFICE = "{" + _ODF + "office:1.0}"
STYLE = "{" + _ODF + "style:1.0}"
TEXT = "{" + _ODF + "text:1.0}"


def _verify_import(path, title, body):
    # Inspect Writer's exported native ODT, independently of the DOCX producer.
    with ZipFile(path) as package:
        content = ET.fromstring(package.read("content.xml"))
        styles = ET.fromstring(package.read("styles.xml"))
    story = content.find(f"{OFFICE}body/{OFFICE}text")
    assert story is not None
    paragraphs = [el for el in story.iter() if el.tag in (TEXT + "h", TEXT + "p")]
    assert len(paragraphs) == 2
    heading, paragraph = paragraphs
    assert heading in story and paragraph in story
    assert heading.tag == TEXT + "h" and heading.get(TEXT + "outline-level") == "1"
    assert paragraph.tag == TEXT + "p"
    # These generated paragraphs contain only ordinary text. itertext alone
    # would silently discard an ODF tab, explicit extra space, or line break.
    assert all(
        node.tag == TEXT + "span"
        for el in paragraphs
        for node in el.iter()
        if node is not el
    )
    assert ["".join(el.itertext()) for el in paragraphs] == [title, body]
    named = {
        el.get(STYLE + "name"): el
        for el in styles.iter(STYLE + "style")
        if el.get(STYLE + "family") == "paragraph"
    }
    heading_style = named[heading.attrib[TEXT + "style-name"]]
    assert heading_style.get(STYLE + "display-name") == "Heading 1"
    assert heading_style.get(STYLE + "default-outline-level") == "1"
    assert paragraph.get(TEXT + "style-name") == "Standard"


def _fingerprint(path):
    info = path.stat()
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        hashlib.sha256(path.read_bytes()).digest(),
    )


def _publish(browser, folder):
    from .check import wait
    from .driver import Session

    originals = {}
    session = Session(
        browser,
        {"Inbox": folder},
        delay=80,
        documents=True,
        portable=True,
        reorder=False,
    )
    try:
        page = session.page
        for row in CATALOG:
            source = folder / row.filename
            docx = source.with_suffix(".docx")
            page.fill("#request", "Save " + row.label)
            page.click("#prepare")
            session.tick()
            assert page.inner_text("#filename") == source.name and not source.exists()
            page.click("#save")
            session.tick()
            wait(session, lambda: page.evaluate("stage==='complete'"))
            assert source.read_bytes() == FILES[row.key]
            originals[source] = _fingerprint(source)
            page.click("#make-document")
            session.tick()
            assert page.evaluate(
                "stage==='review' && document.activeElement===by('stop')"
            )
            assert page.inner_text("#document-source") == source.name
            assert page.inner_text("#document-destination") == "Inbox"
            assert page.inner_text("#filename") == docx.name and not docx.exists()
            page.click("#save")
            session.tick()
            wait(session, lambda: page.evaluate("stage==='complete'"))
            originals[docx] = _fingerprint(docx)
        assert session.writer.portable
        assert (
            session.saved
            == session.delivered
            == session.writer.published
            == len(CATALOG)
        )
        return originals
    finally:
        session.close()


def check(browser):
    if not __debug__:
        raise RuntimeError("Run the check with assertions enabled.")
    office = shutil.which("libreoffice") or shutil.which("soffice")
    if not sys.platform.startswith("linux") or not office:
        raise RuntimeError("This check requires Linux and local LibreOffice Writer.")
    with TemporaryDirectory(prefix="glide-generated-import-") as tmp:
        root = Path(tmp).resolve()
        originals_dir, converted = root / "approved", root / "converted"
        originals_dir.mkdir()
        converted.mkdir()
        originals = _publish(browser, originals_dir)
        docx = [(originals_dir / row.filename).with_suffix(".docx") for row in CATALOG]
        args = [
            office,
            "-env:UserInstallation=" + (root / "profile").as_uri(),
            "--headless",
        ]
        options = {
            "cwd": root,
            "capture_output": True,
            "timeout": 60,
            "env": {**os.environ, "LC_ALL": "C", "SAL_USE_VCLPLUGIN": "svp"},
        }
        version = subprocess.run(
            [*args, "--version"], check=True, **options
        ).stdout.decode("ascii")
        match = re.search(r"\bLibreOffice (\d+(?:\.\d+){1,3})\b", version)
        assert match
        subprocess.run(
            [*args, "--convert-to", "odt:writer8", "--outdir", str(converted), *docx],
            check=True,
            **options,
        )
        assert {p.name for p in converted.iterdir()} == {p.stem + ".odt" for p in docx}
        for row, path in zip(CATALOG, docx, strict=True):
            title, separator, body, end = FILES[row.key].decode("utf-8").split("\n")
            assert separator == end == ""
            _verify_import(converted / (path.stem + ".odt"), title, body)
        assert {p: _fingerprint(p) for p in originals_dir.iterdir()} == originals
        return {
            "synthetic": True,
            "browser_version": browser.version,
            "writer_version": match.group(1),
            "separately_approved_docx": len(docx),
            "writer_imports": len(docx),
            "heading1_and_exact_body": len(docx),
            "unchanged_txt_and_docx": len(originals),
            "generated_docx_set_sha256": hashlib.sha256(
                b"".join(originals[p][-1] for p in docx)
            ).hexdigest(),
        }


def main():
    from playwright.sync_api import sync_playwright

    from .driver import launch

    args = argparse.ArgumentParser(description=__doc__).parse_args()
    args.headless, args.edge = True, False
    with sync_playwright() as pw:
        browser = launch(pw, args)
        try:
            print(json.dumps(check(browser), indent=2))
        finally:
            browser.close()


if __name__ == "__main__":
    main()
