"""Create and verify fresh Writer or Calc files in an isolated LibreOffice process."""

import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zipfile import BadZipFile, ZipFile

if __package__:
    from .chart import ChartError, read_chart
    from .chart import write_input as write_chart_input
else:
    from chart import ChartError, read_chart
    from chart import write_input as write_chart_input

ODF = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "of": "urn:oasis:names:tc:opendocument:xmlns:of:1.2",
}
WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML_CHARACTERS = re.compile(r"[\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]*\Z")
OOXML_ESCAPE = re.compile(r"_x([0-9a-fA-F]{4})_")
PARAGRAPH_BREAKS = {"\r": "CarriageReturn", "\r\n": "CarriageReturnLineFeed"}
MAX_EXACT_INTEGER = 10**15 - 1
FILTERS = {
    "writer": ("fodt", "docx:Office Open XML Text"),
    "calc": ("fods", "xlsx:Calc MS Excel 2007 XML"),
}
PDF_FILTER = "pdf:calc_pdf_Export"


class OfficeError(Exception):
    pass


def _plain_text(value):
    return type(value) is str and XML_CHARACTERS.fullmatch(value) is not None


def _action_data(action, app):
    if app == "writer" and action.get("verb") == "heading":
        if set(action) != {"verb", "title", "text"}:
            raise OfficeError("A heading document needs a title and a body.")
        from native.word_heading import validate_text
        validate_text(action["title"], action["text"])
        return (action["title"], action["text"])
    if (
        app == "calc"
        and action.get("verb") == "pdf"
        and set(action) == {"verb", "text"}
    ):
        text = action["text"]
        if (
            not _plain_text(text)
            or not text.strip()
            or not text.isprintable()
            or len(text) > 480
        ):
            raise OfficeError(
                "A PDF requires one line of up to 480 printable characters."
            )
        return text
    if app == "writer" and set(action) == {"verb", "text"}:
        if not _plain_text(action["text"]):
            raise OfficeError("Writer requires plain Unicode text supported by XML.")
        return action["text"]
    if app == "calc" and set(action) == {"verb", "items"}:
        chart = action["verb"] == "chart"
        if type(action["items"]) is not list or len(action["items"]) > 1_048_574:
            raise OfficeError(
                "Calc requires a list of item rows that fits in one worksheet."
            )
        if chart and not 1 <= len(action["items"]) <= 12:
            raise OfficeError("A chart requires 1–12 rows.")
        items = []
        labels = set()
        total = 0
        for item in action["items"]:
            if type(item) is not list or len(item) != 2:
                raise OfficeError(
                    "Each Calc row must be a list containing a name and an integer."
                )
            name, value = item
            if not _plain_text(name) or len(name.encode("utf-16-le")) > 65_534:
                raise OfficeError(
                    "Each Calc name must be plain Unicode text that fits in one cell."
                )
            if type(value) is not int:
                raise OfficeError("Each Calc value must be an integer.")
            if abs(value) > MAX_EXACT_INTEGER:
                raise OfficeError(
                    "A Calc value exceeds the supported range for exact integers."
                )
            if chart:
                if (
                    not re.fullmatch(r"[^=+@\-\s][^\r\n]{0,47}", name)
                    or not name.isprintable()
                    or name.strip() != name
                    or name.casefold() in labels
                    or abs(value) > 10**8
                ):
                    raise OfficeError("Unsupported chart label or value.")
                labels.add(name.casefold())
            total += value
            items.append((name, value))
        if abs(total) > MAX_EXACT_INTEGER:
            raise OfficeError(
                "The Calc total exceeds the supported range for exact integers."
            )
        return items
    raise OfficeError(
        "Use exactly a write or PDF action with text, or a sheet or chart action with items."
    )


def _append_text(paragraph, value):
    """Use explicit ODF elements so whitespace and markup-like characters stay literal."""
    previous = None
    for token in re.findall(r" +|\t|[^ \t]+", value):
        if token[0] == " ":
            previous = ET.SubElement(paragraph, "text:s", {"text:c": str(len(token))})
        elif token == "\t":
            previous = ET.SubElement(paragraph, "text:tab")
        elif previous is None:
            paragraph.text = token
        else:
            previous.tail = token


def _sum_range(items):
    return ("B2", f"B{len(items) + 1}") if items else ("B1", "B1")


def _write_paragraphs(document, value):
    parts = re.split(r"(\r\n|\r|\n)", value)
    endings = [*parts[1::2], ""]
    if "\r" in value:
        # Word represents each newline as a paragraph break. Style names retain the
        # original CR and CRLF sequences without changing how the paragraphs look.
        styles = ET.SubElement(document, "office:styles")
        for ending, name in PARAGRAPH_BREAKS.items():
            if ending in endings:
                ET.SubElement(
                    styles,
                    "style:style",
                    {"style:name": name, "style:family": "paragraph"},
                )
    body = ET.SubElement(ET.SubElement(document, "office:body"), "office:text")
    for line, ending in zip(parts[::2], endings, strict=True):
        name = PARAGRAPH_BREAKS.get(ending)
        attributes = {"text:style-name": name} if name else {}
        _append_text(ET.SubElement(body, "text:p", attributes), line)


def _write_pdf_sheet(document, value):
    """Lay out literal PDF text on one A4 page using Calc's PDF exporter."""
    styles = ET.SubElement(document, "office:automatic-styles")
    page = ET.SubElement(styles, "style:page-layout", {"style:name": "PageLayout"})
    ET.SubElement(
        page,
        "style:page-layout-properties",
        {"fo:page-width": "21cm", "fo:page-height": "29.7cm", "fo:margin": "2cm"},
    )
    for family, properties in (
        ("table", {}),
        ("table-column", {"style:column-width": "16.8cm"}),
        ("table-row", {"style:row-height": "22cm"}),
        ("table-cell", {"fo:wrap-option": "wrap", "style:vertical-align": "top"}),
    ):
        attributes = {"style:name": family, "style:family": family}
        if family == "table":
            attributes["style:master-page-name"] = "PDFPage"
        style = ET.SubElement(styles, "style:style", attributes)
        if properties:
            ET.SubElement(style, f"style:{family}-properties", properties)
        if family == "table-cell":
            ET.SubElement(style, "style:text-properties", {"fo:font-size": "11pt"})
    masters = ET.SubElement(document, "office:master-styles")
    master = ET.SubElement(
        masters,
        "style:master-page",
        {"style:name": "PDFPage", "style:page-layout-name": "PageLayout"},
    )
    for name in ("header", "footer"):
        ET.SubElement(master, f"style:{name}", {"style:display": "false"})
    body = ET.SubElement(ET.SubElement(document, "office:body"), "office:spreadsheet")
    table = ET.SubElement(
        body, "table:table", {"table:name": "PDF", "table:style-name": "table"}
    )
    ET.SubElement(table, "table:table-column", {"table:style-name": "table-column"})
    row = ET.SubElement(table, "table:table-row", {"table:style-name": "table-row"})
    cell = ET.SubElement(
        row,
        "table:table-cell",
        {"table:style-name": "table-cell", "office:value-type": "string"},
    )
    _append_text(ET.SubElement(cell, "text:p"), value)


def _write_source(path, app, data, *, pdf=False):
    kind = "text" if app == "writer" else "spreadsheet"
    document = ET.Element(
        "office:document",
        {
            **{f"xmlns:{prefix}": uri for prefix, uri in ODF.items()},
            "office:mimetype": f"application/vnd.oasis.opendocument.{kind}",
            "office:version": "1.3",
        },
    )
    if app == "writer" and isinstance(data, tuple):
        styles = ET.SubElement(document, "office:styles")
        style = ET.SubElement(styles, "style:style", {
            "style:name": "Heading_20_1", "style:display-name": "Heading 1",
            "style:family": "paragraph", "style:default-outline-level": "1",
        })
        ET.SubElement(style, "style:text-properties", {"fo:font-size": "18pt", "fo:font-weight": "bold"})
        body = ET.SubElement(ET.SubElement(document, "office:body"), "office:text")
        _append_text(ET.SubElement(body, "text:h", {
            "text:style-name": "Heading_20_1", "text:outline-level": "1",
        }), data[0])
        _append_text(ET.SubElement(body, "text:p"), data[1])
    elif pdf:
        _write_pdf_sheet(document, data)
    elif app == "writer":
        _write_paragraphs(document, data)
    else:
        body = ET.SubElement(
            ET.SubElement(document, "office:body"), "office:spreadsheet"
        )
        table = ET.SubElement(body, "table:table", {"table:name": "Items"})
        first, last = _sum_range(data)
        for row_values in [("Item", "Value"), *data, ("Total", None)]:
            row = ET.SubElement(table, "table:table-row")
            for value in row_values:
                if isinstance(value, str):
                    cell = ET.SubElement(
                        row,
                        "table:table-cell",
                        {"office:value-type": "string", "office:string-value": value},
                    )
                    if value == "":
                        ET.SubElement(cell, "text:p")
                elif value is None:
                    ET.SubElement(
                        row,
                        "table:table-cell",
                        {"table:formula": f"of:=SUM([.{first}:.{last}])"},
                    )
                else:
                    ET.SubElement(
                        row,
                        "table:table-cell",
                        {"office:value-type": "float", "office:value": str(value)},
                    )
    path.write_bytes(ET.tostring(document, encoding="utf-8", xml_declaration=True))


def _check_stop(stop):
    if stop is None:
        return
    callback = stop if callable(stop) else getattr(stop, "is_set", None)
    if not callable(callback):
        raise OfficeError("Stop must be a callback or an Event.")
    if callback():
        raise OfficeError("Stopped before publishing an artifact.")


def _convert(executable, source, directory, export_filter, stop):
    profile = directory / "profile"
    home = directory / "home"
    home.mkdir(mode=0o700)
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "TMPDIR": str(directory),
        "LC_ALL": "C.UTF-8",
        "SAL_USE_VCLPLUGIN": "svp",
    }
    _check_stop(stop)
    with subprocess.Popen(
        [
            executable,
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--norestore",
            "--convert-to",
            export_filter,
            "--outdir",
            str(directory),
            str(source),
        ],
        cwd=directory,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        deadline = time.monotonic() + 45
        try:
            while time.monotonic() < deadline:
                _check_stop(stop)
                try:
                    if process.wait(timeout=0.15) != 0:
                        raise OfficeError("LibreOffice could not convert the document.")
                    return
                except subprocess.TimeoutExpired:
                    continue
            raise OfficeError("LibreOffice conversion timed out.")
        finally:
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def _word_text(archive):
    document = ET.fromstring(archive.read("word/document.xml"))
    w = f"{{{WORD}}}"
    body = document.find(w + "body")
    if body is None:
        raise OfficeError("Writer output is missing its document body.")
    styles = ET.fromstring(archive.read("word/styles.xml"))
    break_styles = {name: sequence for sequence, name in PARAGRAPH_BREAKS.items()}
    breaks = {}
    for style in styles.findall(w + "style"):
        name = style.find(w + "name")
        if name is not None and name.get(w + "val") in break_styles:
            breaks[style.get(w + "styleId")] = break_styles[name.get(w + "val")]
    paragraphs = []
    for paragraph in body:
        if paragraph.tag == w + "sectPr":
            continue
        if paragraph.tag != w + "p":
            raise OfficeError("Writer output has unexpected content.")
        pieces = []
        for run in paragraph:
            if run.tag == w + "pPr":
                continue
            if run.tag != w + "r":
                raise OfficeError("Writer output has unexpected paragraph content.")
            for part in run:
                if part.tag == w + "t":
                    pieces.append(part.text or "")
                elif part.tag == w + "tab":
                    pieces.append("\t")
                elif part.tag == w + "cr":
                    pieces.append("\r")
                elif (
                    part.tag == w + "br"
                    and part.get(w + "type", "textWrapping") == "textWrapping"
                ):
                    pieces.append("\n")
                elif part.tag != w + "rPr":
                    raise OfficeError("Writer output has unexpected run content.")
        style = paragraph.find(f"{w}pPr/{w}pStyle")
        ending = breaks.get(style.get(w + "val")) if style is not None else None
        paragraphs.append(("".join(pieces), ending))
    if not paragraphs:
        raise OfficeError("Writer output is missing its paragraphs.")
    if paragraphs[-1][1] is not None:
        raise OfficeError("Writer output is missing its final paragraph.")
    return (
        "".join(text + (ending or "\n") for text, ending in paragraphs[:-1])
        + paragraphs[-1][0]
    )


def _sheet_text(element):
    if element is None:
        raise OfficeError("Calc output is missing its cell text.")
    content = "".join(part.text or "" for part in element.iter(f"{{{SHEET}}}t"))
    return OOXML_ESCAPE.sub(lambda match: chr(int(match[1], 16)), content)


def _sheet_cells(archive):
    s = f"{{{SHEET}}}"
    strings = []
    if "xl/sharedStrings.xml" in archive.namelist():
        shared = ET.fromstring(archive.read("xl/sharedStrings.xml"))
        strings = [_sheet_text(item) for item in shared.findall(s + "si")]
    worksheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    if worksheet.find(s + "hyperlinks") is not None:
        raise OfficeError("Calc output contains hyperlinks.")
    cells = {}
    for cell in worksheet.findall(f"{s}sheetData/{s}row/{s}c"):
        coordinate = cell.attrib["r"]
        formula = cell.findtext(s + "f")
        if coordinate in cells:
            raise OfficeError("Calc output contains duplicate cells.")
        kind = cell.get("t", "n")
        value = cell.findtext(s + "v")
        if kind == "s":
            value = strings[int(value)]
        elif kind == "inlineStr":
            value = _sheet_text(cell.find(s + "is"))
        elif kind == "n" and value is not None:
            number = Decimal(value)
            if not number.is_finite() or number != number.to_integral_value():
                raise OfficeError("Calc output contains a non-integer value.")
            value = int(number)
        else:
            raise OfficeError("Calc output contains an unexpected cell type.")
        cells[coordinate] = (value, formula)
    return cells


def _read_back(path, app, data, *, chart=False):
    with ZipFile(path) as archive:
        for part in archive.namelist():
            if part.startswith("xl/externalLinks/"):
                raise OfficeError("The Office output contains external references.")
            if part.endswith(".rels"):
                relationships = ET.fromstring(archive.read(part))
                if any(item.get("TargetMode") == "External" for item in relationships):
                    raise OfficeError("The Office output contains external references.")
        if app == "writer":
            if isinstance(data, tuple):
                from native.word_heading import read_back
                read_back(path, *data, formatted=True)
                return {"title": data[0], "text": data[1], "level": 1}
            text = _word_text(archive)
            if text != data:
                raise OfficeError("Writer readback did not match the requested text.")
            return {"text": text}
        cells = _sheet_cells(archive)
        if chart:
            rows = [("Item", "Value"), *data]
            expected = {
                f"{column}{row}": (value, None)
                for row, pair in enumerate(rows, 1)
                for column, value in zip("AB", pair, strict=True)
            }
            worksheets = [
                part
                for part in archive.namelist()
                if re.fullmatch(r"xl/worksheets/[^/]+\.xml", part)
            ]
            if cells != expected or worksheets != ["xl/worksheets/sheet1.xml"]:
                raise OfficeError(
                    "Chart workbook cells did not match the requested rows."
                )
            if "xl/sharedStrings.xml" in archive.namelist():
                strings = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                used = {"Item", "Value", *(label for label, _ in data)}
                if {
                    _sheet_text(item) for item in strings.findall(f"{{{SHEET}}}si")
                } != used:
                    raise OfficeError("Chart workbook contains unexpected text.")
            return {"rows": [list(row) for row in rows], **read_chart(archive, data)}
    expected = [("Item", "Value"), *data, ("Total", sum(value for _, value in data))]
    first, last = _sum_range(data)
    formula = f"SUM({first}:{last})"
    rows = []
    for index, (left, right) in enumerate(expected, 1):
        actual_left = cells.pop(f"A{index}", None)
        actual_right = cells.pop(f"B{index}", None)
        expected_formula = formula if index == len(expected) else None
        if actual_left != (left, None) or actual_right != (right, expected_formula):
            raise OfficeError(
                "Calc readback did not match the requested cells and computed total."
            )
        rows.append([actual_left[0], actual_right[0]])
    if cells:
        raise OfficeError("Calc output contains unexpected cells.")
    return {"rows": rows, "formula": actual_right[1], "total": actual_right[0]}


def _read_pdf(path, data, extractor):
    try:
        result = subprocess.run(
            [extractor, "-enc", "UTF-8", str(path), "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=10,
        )
        pages = result.stdout.decode("utf-8").split("\f")
    except (subprocess.SubprocessError, UnicodeDecodeError) as error:
        raise OfficeError("Could not extract text from the generated PDF.") from error
    if len(pages) != 2 or pages[1].strip():
        raise OfficeError("The generated PDF must have one page.")
    # A rendered line break can split a space or occur within a long word.
    lines = (" ".join(line.split()) for line in pages[0].splitlines())
    pattern = " ?".join(re.escape(line) for line in lines if line)
    text = " ".join(data.split())
    if re.fullmatch(pattern, text) is None:
        raise OfficeError("PDF readback did not match the requested text.")
    return {"text": text}


def _publish(path, destination, stop):
    _check_stop(stop)
    destination.mkdir(mode=0o700)
    artifact = destination / path.name
    try:
        with tempfile.NamedTemporaryFile(dir=destination) as staging:
            with path.open("rb") as source:
                shutil.copyfileobj(source, staging)
            staging.flush()
            _check_stop(stop)
            os.link(staging.name, artifact)
    except BaseException:
        if not any(destination.iterdir()):
            destination.rmdir()
        raise
    return str(artifact)


def run_office(action: dict, *, execute=False, stop=None, output_dir=None) -> dict:
    """Preview or execute a plain-data action. Stop may be a callback or an Event."""
    verb = action.get("verb") if type(action) is dict else None
    app = (
        {"write": "writer", "heading": "writer", "pdf": "calc", "sheet": "calc", "chart": "calc"}.get(verb)
        if type(verb) is str
        else None
    )
    report = {"app": app, "errors": [], "verified": False}
    try:
        data = _action_data(action, app)
        if execute is not True:
            return report
        _check_stop(stop)
        destination = None
        if output_dir is not None:
            destination = Path(output_dir).absolute()
            if os.path.lexists(destination) or not destination.parent.is_dir():
                raise OfficeError(
                    "The output directory must be new and have an existing parent."
                )
        executable = shutil.which("libreoffice") or shutil.which("soffice")
        if executable is None:
            raise OfficeError(
                "Install LibreOffice Writer and Calc in this Linux or WSL environment."
            )
        extractor = None
        if verb == "pdf":
            extractor = shutil.which("pdftotext")
            if extractor is None:
                raise OfficeError(
                    "Install poppler-utils in this Linux or WSL environment to verify PDFs."
                )
        with tempfile.TemporaryDirectory(prefix="glide-office-") as directory_name:
            directory = Path(directory_name).resolve()
            extension, export_filter = FILTERS[app]
            if extractor is not None:
                export_filter = PDF_FILTER
            if verb == "chart":
                artifact = directory / "chart.xlsx"
                source = directory / "input" / artifact.name
                source.parent.mkdir()
                write_chart_input(source, data)
            else:
                name = "document" if verb == "pdf" else app
                source = directory / f"{name}.{extension}"
                artifact = source.with_suffix("." + export_filter.split(":", 1)[0])
                _write_source(source, app, data, pdf=verb == "pdf")
            _convert(executable, source, directory, export_filter, stop)
            if not artifact.is_file():
                raise OfficeError("LibreOffice did not produce the expected artifact.")
            _check_stop(stop)
            readback = (
                _read_pdf(artifact, data, extractor)
                if extractor is not None
                else _read_back(artifact, app, data, chart=verb == "chart")
            )
            _check_stop(stop)
            if destination is not None:
                report["artifact"] = _publish(artifact, destination, stop)
            report.update(verified=True, readback=readback)
    except (OfficeError, ChartError) as error:
        report["errors"].append(str(error))
    except OSError as error:
        report["errors"].append(
            f"Office execution failed ({error.strerror or type(error).__name__})."
        )
    except (
        BadZipFile,
        ET.ParseError,
        InvalidOperation,
        KeyError,
        IndexError,
        ValueError,
        TypeError,
    ):
        report["errors"].append(
            "Office could not validate the action, artifact or execution options."
        )
    return report
