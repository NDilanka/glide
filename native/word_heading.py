"""Review a fresh draft, format its first paragraph in Word, verify and publish."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def validate_text(title, body):
    for text, limit in [(title, 160), (body, 480)]:
        if (
            not isinstance(text, str)
            or not text.strip()
            or not text.isprintable()
            or len(text) > limit
        ):
            raise ValueError(
                "Use one printable title (up to 160 characters) and one body paragraph (up to 480)."
            )


def seed(path, title, body):
    document = ET.Element(W + "document")
    content = ET.SubElement(document, W + "body")
    for text in (title, body):
        p = ET.SubElement(content, W + "p")
        run = ET.SubElement(p, W + "r")
        ET.SubElement(
            run, W + "t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}
        ).text = text
    with ZipFile(path, "x", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", CONTENT_TYPES)
        package.writestr("_rels/.rels", RELS)
        package.writestr(
            "word/document.xml",
            ET.tostring(document, encoding="utf-8", xml_declaration=True),
        )


def read_back(path, title, body, *, formatted):
    with ZipFile(path) as package:
        root = ET.fromstring(package.read("word/document.xml"))
        styles = (
            ET.fromstring(package.read("word/styles.xml"))
            if "word/styles.xml" in package.namelist()
            else ET.Element("styles")
        )
    paragraphs = root.findall(f"{W}body/{W}p")
    texts = ["".join(node.text or "" for node in p.iter(W + "t")) for p in paragraphs]
    unexpected_content = {
        W + tag
        for tag in (
            "tab",
            "br",
            "cr",
            "fldSimple",
            "instrText",
            "fldChar",
            "drawing",
            "object",
            "pict",
            "del",
            "ins",
            "altChunk",
            "tbl",
            "sym",
        )
    }
    if (
        texts != [title, body]
        or len(list(root.iter(W + "p"))) != 2
        or any(node.tag in unexpected_content for node in root.iter())
    ):
        raise ValueError("The saved paragraph contents changed.")
    style_map = {s.get(W + "styleId"): s for s in styles.findall(W + "style")}
    default = next(
        (
            sid
            for sid, style in style_map.items()
            if style.get(W + "type") == "paragraph" and style.get(W + "default") == "1"
        ),
        None,
    )

    def outline(p):
        direct = p.find(f"{W}pPr/{W}outlineLvl")
        p_style = p.find(f"{W}pPr/{W}pStyle")
        style_id = p_style.get(W + "val") if p_style is not None else default
        seen = set()
        while direct is None and style_id:
            if style_id in seen or style_id not in style_map:
                raise ValueError("Invalid paragraph style chain.")
            seen.add(style_id)
            style = style_map[style_id]
            direct = style.find(f"{W}pPr/{W}outlineLvl")
            parent = style.find(W + "basedOn")
            style_id = parent.get(W + "val") if parent is not None else None
        return int(direct.get(W + "val")) if direct is not None else 9

    if [outline(p) for p in paragraphs] != ([0, 9] if formatted else [9, 9]):
        raise ValueError(
            "The saved paragraph outline levels do not match the requested result."
        )
    if formatted:
        selected = paragraphs[0].find(f"{W}pPr/{W}pStyle")
        heading = (
            style_map.get(selected.get(W + "val")) if selected is not None else None
        )
        level = heading.find(f"{W}pPr/{W}outlineLvl") if heading is not None else None
        if (
            heading is None
            or heading.get(W + "type") != "paragraph"
            or heading.get(W + "customStyle") in {"1", "true"}
            or level is None
            or level.get(W + "val") != "0"
        ):
            raise ValueError("Word did not save a built-in level-one paragraph style.")


def package_export(flat, output):
    """Take only the body and style definitions from Word's flat OPC output."""
    ns = "{http://schemas.microsoft.com/office/2006/xmlPackage}"
    package = ET.parse(flat).getroot()
    if package.tag != ns + "package":
        raise ValueError("Expected an Office XML package.")
    types = CONTENT_TYPES.replace(
        "</Types>",
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>',
    )
    links = RELS.replace(
        'officeDocument" Target="word/document.xml', 'styles" Target="styles.xml'
    )
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", types)
        archive.writestr("_rels/.rels", RELS)
        archive.writestr("word/_rels/document.xml.rels", links)
        for name in ("document", "styles"):
            target = f"word/{name}.xml"
            matches = [
                part
                for part in package.findall(ns + "part")
                if part.get(ns + "name") == "/" + target
            ]
            if len(matches) != 1:
                raise ValueError("Missing Word document or style definition.")
            xml = matches[0].find(ns + "xmlData")
            if xml is None or len(xml) != 1 or xml[0].tag != W + name:
                raise ValueError("Unexpected Word part.")
            part = xml[0]
            # Prefixes are reassigned by the XML serializer.
            part.attrib.pop(
                "{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable",
                None,
            )
            archive.writestr(
                target, ET.tostring(part, encoding="utf-8", xml_declaration=True)
            )


def work(mode, title, body, output, *, stop=None):
    def check_stop():
        if stop is not None and stop.is_set():
            raise InterruptedError("Stopped before publishing the heading document.")

    validate_text(title, body)
    check_stop()
    if mode == "preview":
        return {
            "mode": "preview",
            "operation": "Apply Heading 1",
            "title": title,
            "body": body,
        }
    if os.name != "nt":
        raise ValueError("The Word action requires desktop Microsoft Word on Windows.")
    if mode not in {"apply", "stop", "stale"}:
        raise ValueError("Unknown operation.")
    script = Path(__file__).with_suffix(".ps1").resolve()
    # Stage on the publication volume for a final Windows no-overwrite rename.
    publish = mode == "apply" and output is not None
    if publish:
        output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="glide-word-heading-",
        dir=output.resolve()
        if publish
        else Path(tempfile.gettempdir()).resolve(),
        ignore_cleanup_errors=True,
    ) as folder:
        stage = Path(folder).resolve()
        source = stage / "source.docx"
        seed(source, title, body)
        read_back(source, title, body, formatted=False)
        digest = hashlib.sha256(source.read_bytes()).digest()
        if mode == "stale":
            shutil.copyfile(source, stage / "replacement.docx")
        request = {
            "mode": mode,
            "title": title,
            "body": body,
            "source_sha256": digest.hex(),
        }
        (stage / "request.json").write_text(json.dumps(request), encoding="utf-8")
        command = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-STA",
            "-File",
            str(script),
        ]
        check_stop()
        with subprocess.Popen(
            command,
            cwd=stage,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as child:
            try:
                deadline = time.monotonic() + 70
                while child.poll() is None:
                    check_stop()
                    if time.monotonic() > deadline:
                        raise subprocess.TimeoutExpired(command, 70)
                    time.sleep(0.05)
                code = child.returncode
            except (KeyboardInterrupt, subprocess.TimeoutExpired, InterruptedError):
                (stage / "cancel").touch()
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise RuntimeError(
                        "Word automation did not exit. Check Word before retrying."
                    ) from None
                raise
        if code != 0:
            raise ValueError("Word did not complete the scoped edit.")
        result = json.loads((stage / "result.json").read_text(encoding="utf-8-sig"))
        expected = {"apply": "applied", "stop": "revoked", "stale": "stale-document"}[
            mode
        ]
        if result != {"outcome": expected, "mutations": int(mode == "apply")}:
            raise ValueError("Unexpected Word dispatch outcome.")
        if hashlib.sha256(source.read_bytes()).digest() != digest:
            raise ValueError("The source document changed.")
        saved = stage / "checked.docx"
        package_export(stage / "export.xml", saved)
        read_back(saved, title, body, formatted=mode == "apply")
        check_stop()
        if publish:
            final = output.resolve() / f"Word-heading-{uuid.uuid4().hex}.docx"
            saved.rename(final)
            result["artifact"] = str(final)
        return dict(result, independent_docx_readback=True, word_process_exited=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", default="Quarterly review")
    parser.add_argument("--body", default="The team meets at noon.")
    parser.add_argument("--output-dir", type=Path, default=Path("Results"))
    group = parser.add_mutually_exclusive_group()
    for flag, mode in [
        ("--apply", "apply"),
        ("--check-stop", "stop"),
        ("--check-stale", "stale"),
    ]:
        group.add_argument(flag, dest="mode", action="store_const", const=mode)
    args = parser.parse_args()
    try:
        result = work(args.mode or "preview", args.title, args.body, args.output_dir)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
