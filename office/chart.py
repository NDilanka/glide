"""Generate a one-series workbook for Calc and check its native chart XML."""

import posixpath
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
GRAPHIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
C = f"{{{CHART_NS}}}"
S = f"{{{SHEET_NS}}}"
R = f"{{{REL_NS}}}"


class ChartError(ValueError):
    pass


def _text(value):
    # Escape literal strings that look like OOXML control-character escapes.
    return escape(re.sub(r"_(?=x[0-9a-fA-F]{4}_)", "_x005F_", value))


def _relationships(kind, target):
    return (
        f'<Relationships xmlns="{PACKAGE_NS}">'
        f'<Relationship Id="rId1" Type="{REL_NS}/{kind}" Target="{target}"/>'
        "</Relationships>"
    )


def _reference(kind, reference, values):
    points = "".join(
        f'<c:pt idx="{i}"><c:v>{_text(str(value))}</c:v></c:pt>'
        for i, value in enumerate(values)
    )
    format_code = "<c:formatCode>General</c:formatCode>" if kind == "num" else ""
    return (
        f"<c:{kind}Ref><c:f>{reference}</c:f><c:{kind}Cache>{format_code}"
        f'<c:ptCount val="{len(values)}"/>{points}</c:{kind}Cache></c:{kind}Ref>'
    )


def _chart_xml(items):
    labels, values = zip(*items, strict=True)
    end = len(items) + 1
    series_name = _reference("str", "Items!$B$1", ["Value"])
    categories = _reference("str", f"Items!$A$2:$A${end}", labels)
    amounts = _reference("num", f"Items!$B$2:$B${end}", values)
    return f'''<c:chartSpace xmlns:c="{CHART_NS}" xmlns:a="{GRAPHIC_NS}"><c:chart><c:plotArea>
  <c:layout/>
  <c:barChart><c:barDir val="bar"/><c:grouping val="clustered"/>
    <c:ser><c:idx val="0"/><c:order val="0"/><c:tx>{series_name}</c:tx>
      <c:spPr><a:solidFill><a:srgbClr val="236798"/></a:solidFill></c:spPr>
      <c:dLbls><c:showVal val="1"/></c:dLbls>
      <c:cat>{categories}</c:cat><c:val>{amounts}</c:val>
    </c:ser><c:axId val="10"/><c:axId val="20"/>
  </c:barChart>
  <c:catAx><c:axId val="10"/><c:scaling><c:orientation val="maxMin"/></c:scaling>
    <c:axPos val="l"/><c:crossAx val="20"/><c:crosses val="autoZero"/>
  </c:catAx>
  <c:valAx><c:axId val="20"/><c:scaling><c:orientation val="minMax"/></c:scaling>
    <c:axPos val="b"/><c:majorGridlines/><c:crossAx val="10"/><c:crosses val="max"/>
  </c:valAx>
</c:plotArea></c:chart></c:chartSpace>'''


def write_input(path, items):
    rows = [
        (
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Item</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Value</t></is></c></row>'
        )
    ]
    for index, (label, value) in enumerate(items, 2):
        rows.append(
            f'<row r="{index}"><c r="A{index}" t="inlineStr"><is><t>{_text(label)}</t>'
            f'</is></c><c r="B{index}"><v>{value}</v></c></row>'
        )
    draw = f'''<xdr:wsDr xmlns:xdr="{DRAWING_NS}" xmlns:a="{GRAPHIC_NS}" xmlns:r="{REL_NS}">
<xdr:twoCellAnchor>
  <xdr:from><xdr:col>3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>
  <xdr:to><xdr:col>13</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>25</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>
  <xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="Chart"/>
    <xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm>
    <a:graphic><a:graphicData uri="{CHART_NS}"><c:chart xmlns:c="{CHART_NS}" r:id="rId1"/>
    </a:graphicData></a:graphic>
  </xdr:graphicFrame><xdr:clientData/>
</xdr:twoCellAnchor></xdr:wsDr>'''
    parts = {
        "xl/workbook.xml": (
            f'<workbook xmlns="{SHEET_NS}" xmlns:r="{REL_NS}"><sheets>'
            '<sheet name="Items" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'<worksheet xmlns="{SHEET_NS}" xmlns:r="{REL_NS}">'
            '<cols><col min="1" max="1" width="28" customWidth="1"/></cols>'
            f'<sheetData>{"".join(rows)}</sheetData><drawing r:id="rId1"/></worksheet>'
        ),
        "xl/drawings/drawing1.xml": draw,
        "xl/charts/chart1.xml": _chart_xml(items),
    }
    types = (
        "spreadsheetml.sheet.main",
        "spreadsheetml.worksheet",
        "drawing",
        "drawingml.chart",
    )
    overrides = "".join(
        f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>'
        for part, kind in zip(parts, types, strict=True)
    )
    parts.update(
        {
            "[Content_Types].xml": (
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                f"{overrides}</Types>"
            ),
            "_rels/.rels": _relationships("officeDocument", "xl/workbook.xml"),
            "xl/_rels/workbook.xml.rels": _relationships(
                "worksheet", "worksheets/sheet1.xml"
            ),
            "xl/worksheets/_rels/sheet1.xml.rels": _relationships(
                "drawing", "../drawings/drawing1.xml"
            ),
            "xl/drawings/_rels/drawing1.xml.rels": _relationships(
                "chart", "../charts/chart1.xml"
            ),
        }
    )
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for part, xml in parts.items():
            archive.writestr(part, xml)


def _linked_part(archive, source, element, kind):
    folder, filename = posixpath.split(source)
    path = posixpath.join(folder, "_rels", filename + ".rels")
    relationships = ET.fromstring(archive.read(path))
    if element is None:
        raise ChartError(f"The chart workbook is missing its {kind} link.")
    matches = [
        link
        for link in relationships
        if link.get("Id") == element.get(R + "id")
        and link.get("Type") == REL_NS + "/" + kind
        and link.get("TargetMode") != "External"
    ]
    if len(matches) != 1:
        raise ChartError(f"The chart workbook has an invalid {kind} link.")
    target = matches[0].attrib["Target"]
    return posixpath.normpath(
        target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
    )


def _read_reference(series, role, kind, reference, expected):
    node = series.find(f"{C}{role}/{C}{kind}Ref")
    if (
        node is None
        or node.findtext(C + "f", "").replace("'Items'!", "Items!") != reference
    ):
        raise ChartError(f"The chart has an unexpected {role} reference.")
    cache = node.find(f"{C}{kind}Cache")
    if cache is None:
        raise ChartError(f"The chart is missing the {role} data cache.")
    count = cache.find(C + "ptCount")
    points = cache.findall(C + "pt")
    if (
        count is None
        or count.get("val") != str(len(expected))
        or len(points) != len(expected)
    ):
        raise ChartError(f"The chart has an incorrect number of {role} entries.")
    for index, (point, value) in enumerate(zip(points, expected, strict=True)):
        actual = point.findtext(C + "v")
        if kind == "num" and actual is not None:
            actual = Decimal(actual)
        if point.get("idx") != str(index) or actual != value:
            raise ChartError(f"The chart {role} data did not match the approved rows.")


def read_chart(archive, items):
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    sheets = workbook.findall(f"{S}sheets/{S}sheet")
    if (
        len(sheets) != 1
        or sheets[0].get("name") != "Items"
        or sheets[0].get("state", "visible") != "visible"
    ):
        raise ChartError("The chart workbook must contain one visible Items sheet.")
    sheet_path = _linked_part(archive, "xl/workbook.xml", sheets[0], "worksheet")
    if sheet_path != "xl/worksheets/sheet1.xml":
        raise ChartError("The chart workbook has an unexpected worksheet.")
    sheet = ET.fromstring(archive.read(sheet_path))
    drawings = sheet.findall(S + "drawing")
    if len(drawings) != 1:
        raise ChartError("The chart worksheet must have one drawing.")
    drawing_path = _linked_part(archive, sheet_path, drawings[0], "drawing")
    drawing = ET.fromstring(archive.read(drawing_path))
    references = list(drawing.iter(C + "chart"))
    if len(drawing) != 1 or len(references) != 1:
        raise ChartError("The chart worksheet must contain one embedded chart.")
    chart_path = _linked_part(archive, drawing_path, references[0], "chart")
    # Calc 26 writes separate Office 2012 style and color definitions.
    # Accept only known companion parts, never a second plot in disguise.
    chart_style = "{http://schemas.microsoft.com/office/drawing/2012/chartStyle}"
    metadata = {
        "xl/charts/style1.xml": chart_style + "chartStyle",
        "xl/charts/colors1.xml": chart_style + "colorStyle",
    }
    parts = [p for p in archive.namelist() if re.fullmatch(r"xl/charts/[^/]+\.xml", p)]
    if (
        chart_path != "xl/charts/chart1.xml"
        or parts.count(chart_path) != 1
        or len(set(parts)) != len(parts)
        or any(p not in metadata or ET.fromstring(archive.read(p)).tag != metadata[p]
               for p in parts if p != chart_path)
    ):
        raise ChartError("The workbook contains unexpected chart parts.")
    chart = ET.fromstring(archive.read(chart_path))
    plot = chart.find(f"{C}chart/{C}plotArea")
    bars = [] if plot is None else [part for part in plot if part.tag.endswith("Chart")]
    if len(bars) != 1 or bars[0].tag != C + "barChart":
        raise ChartError("The workbook is missing its native bar chart.")
    direction = bars[0].find(C + "barDir")
    series = bars[0].findall(C + "ser")
    if direction is None or direction.get("val") != "bar" or len(series) != 1:
        raise ChartError("The chart must have one horizontal bar series.")
    color = series[0].find(f"{C}spPr/{{{GRAPHIC_NS}}}solidFill/{{{GRAPHIC_NS}}}srgbClr")
    if color is None or color.get("val", "").casefold() != "236798":
        raise ChartError("The horizontal bars are missing their visible fill.")
    labels, values = zip(*items, strict=True)
    end = len(items) + 1
    category_reference = f"Items!$A$2:$A${end}"
    value_reference = f"Items!$B$2:$B${end}"
    _read_reference(series[0], "tx", "str", "Items!$B$1", ["Value"])
    _read_reference(series[0], "cat", "str", category_reference, labels)
    _read_reference(series[0], "val", "num", value_reference, values)
    if list(chart.iter(C + "externalData")) or len(list(chart.iter(C + "f"))) != 3:
        raise ChartError("The chart contains unexpected data references.")
    return {"chart": "bar", "categories": category_reference, "values": value_reference}
