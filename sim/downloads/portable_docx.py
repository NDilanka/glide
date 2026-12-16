"""Create a two-paragraph Heading 1 DOCX entirely in memory."""

from io import BytesIO
from threading import Event
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo

from native.word_heading import RELS, W, read_back, validate_text

_CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

_STYLE_REL = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_WORD_NS = W[1:-1]
_STYLES = f"""<w:styles xmlns:w="{_WORD_NS}">
<w:style w:type="paragraph" w:default="1" w:styleId="Normal">
  <w:name w:val="Normal"/><w:qFormat/>
</w:style>
<w:style w:type="paragraph" w:styleId="Heading1">
  <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
  <w:pPr><w:keepNext/><w:keepLines/><w:outlineLvl w:val="0"/></w:pPr>
  <w:rPr><w:b/><w:sz w:val="32"/></w:rPr>
</w:style>
</w:styles>"""


def render(title: str, body: str, stop: Event) -> bytes:
    """Return a reproducible document after verifying both paragraphs and styles."""
    if not isinstance(stop, Event) or stop.is_set():
        raise ValueError("Document creation stopped.")
    validate_text(title, body)
    document = f"""<w:document xmlns:w="{_WORD_NS}"><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t xml:space="preserve">{escape(title)}</w:t></w:r></w:p>
<w:p><w:r><w:t xml:space="preserve">{escape(body)}</w:t></w:r></w:p>
</w:body></w:document>"""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, contents in (
            ("[Content_Types].xml", _CONTENT_TYPES),
            ("_rels/.rels", RELS),
            ("word/document.xml", document),
            ("word/_rels/document.xml.rels", _STYLE_REL),
            ("word/styles.xml", _STYLES),
        ):
            # ZipInfo uses the fixed DOS epoch and stores bytes uncompressed.
            # Set the originating system explicitly for identical cross-platform headers.
            entry = ZipInfo(name)
            entry.create_system = 0
            entry.external_attr = 0x20  # regular DOS archive file
            archive.writestr(entry, contents.encode("utf-8"))
    read_back(buffer, title, body, formatted=True)
    if stop.is_set():
        raise ValueError("Document creation stopped.")
    return buffer.getvalue()
