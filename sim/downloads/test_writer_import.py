"""Negative controls for the independent inspection of Writer's native output."""

import unittest
from io import BytesIO
from zipfile import ZipFile

from .check_writer_import import OFFICE, STYLE, TEXT, _verify_import


class WriterImportTests(unittest.TestCase):
    def test_native_heading_style_and_both_exact_paragraphs_are_required(self):
        ns = f'xmlns:o="{OFFICE[1:-1]}" xmlns:t="{TEXT[1:-1]}" xmlns:s="{STYLE[1:-1]}"'
        content = (
            f"<o:document-content {ns}><o:body><o:text>"
            '<t:h t:outline-level="1" t:style-name="Heading">Title</t:h>'
            '<t:p t:style-name="Standard">Body</t:p>'
            "</o:text></o:body></o:document-content>"
        )
        styles = (
            f"<o:document-styles {ns}><o:styles>"
            '<s:style s:name="Heading" s:family="paragraph" '
            's:display-name="Heading 1" s:default-outline-level="1"/>'
            "</o:styles></o:document-styles>"
        )
        for label, story, definitions in (
            ("exact", content, styles),
            ("ordinary paragraph", content.replace("t:h", "t:p"), styles),
            ("incorrect named style", content, styles.replace("Heading 1", "Title")),
            ("incorrect heading text", content.replace(">Title<", ">Title!<"), styles),
            ("altered body", content.replace("Body", "New body"), styles),
            ("extra ODF space", content.replace("Body", "Body<t:s/>"), styles),
            (
                "extra paragraph",
                content.replace("</o:text>", "<t:p/></o:text>"),
                styles,
            ),
        ):
            with self.subTest(label=label):
                data = BytesIO()
                with ZipFile(data, "w") as package:
                    package.writestr("content.xml", story)
                    package.writestr("styles.xml", definitions)
                if label == "exact":
                    _verify_import(data, "Title", "Body")
                else:
                    with self.assertRaises(AssertionError):
                        _verify_import(data, "Title", "Body")
