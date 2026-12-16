"""Exercise the streaming room's scene reader against real pixels."""

import io
import os
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .stream_screen import _line_boxes, read_scene
from .stream_screen import test_card as render_test_card


class SceneOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tessdata = os.environ.get("GLIDE_TESSDATA")
        if not tessdata or not (Path(tessdata) / "eng.traineddata").is_file():
            raise unittest.SkipTest(
                "Set GLIDE_TESSDATA to an English tessdata directory"
            )
        cls.tessdata = Path(tessdata)

    def test_desktop_cards_from_pixels(self):
        for alternate in (False, True):
            with self.subTest(alternate=alternate):
                source = render_test_card(alternate=alternate)
                scene, boxes = read_scene(source, self.tessdata, 5 + alternate)
                expected = {
                    "Menu",
                    "Toolbar",
                    "Photos" if alternate else "Calendar",
                    "Settings",
                    "Downloads",
                    "Messages",
                }
                self.assertEqual(scene.revision, 5 + alternate)
                self.assertEqual(set(scene.labels), expected)
                self.assertEqual(scene.ambiguous, ())
                self.assertEqual(tuple(boxes), scene.labels)
                with Image.open(io.BytesIO(scene.png)) as visible:
                    self.assertEqual(visible.size, (1024, 640))
                    self.assertEqual(visible.tobytes(), source.tobytes())
                    for left, top, right, bottom in boxes.values():
                        self.assertTrue(0 <= left < right <= visible.width)
                        self.assertTrue(0 <= top < bottom <= visible.height)
                in_order = sorted(("Menu", "Toolbar"), key=lambda text: boxes[text][0])
                self.assertEqual(in_order[0], "Toolbar" if alternate else "Menu")

    def test_whole_lines_and_duplicate_case_variants(self):
        image = Image.new("RGB", (940, 470), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=42)
        lines = ((40, "Open Panel"), (170, "open panel"), (300, "Open Panel Settings"))
        for y, text in lines:
            draw.text((55, y), text, fill="black", font=font)
        scene, boxes = read_scene(image, self.tessdata, 1)
        self.assertEqual(scene.labels, ("Open Panel Settings",))
        self.assertEqual(scene.ambiguous, ("Open Panel",))
        left, top, right, bottom = boxes["Open Panel Settings"]
        self.assertTrue(54 <= left < 65 and right > 420)
        self.assertTrue(300 < top < bottom < 362)

    def test_downsampled_ocr_uses_original_png_coordinates(self):
        source = render_test_card()
        _, small = read_scene(source, self.tessdata, 1)
        scale = 2.5
        large = source.resize((2560, 1600))
        scene, boxes = read_scene(large, self.tessdata, 2)
        self.assertEqual(set(boxes), set(small))
        with Image.open(io.BytesIO(scene.png)) as visible:
            self.assertEqual(visible.size, large.size)
        for label, box in boxes.items():
            with self.subTest(label=label):
                for actual, reference in zip(box, small[label]):
                    self.assertAlmostEqual(actual, reference * scale, delta=5)

    def test_transparent_text_is_invisible_to_ocr_and_in_png(self):
        source = render_test_card()
        source.putalpha(0)
        scene, boxes = read_scene(source, self.tessdata, 1)
        self.assertEqual(scene.labels, ())
        self.assertEqual(boxes, {})
        with Image.open(io.BytesIO(scene.png)) as visible:
            self.assertEqual(visible.getextrema(), ((255, 255),) * 3)

    def test_excessive_geometry_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Invalid screen image"):
            read_scene(Image.new("RGB", (9000, 1)), self.tessdata, 1)


class LineConfidenceTests(unittest.TestCase):
    def test_low_confidence_word_or_duplicate_suppresses_entire_line(self):
        tsv = (
            "5\t1\t1\t1\t1\t1\t15\t15\t75\t20\t95\tToolbar\n"
            "5\t1\t1\t1\t2\t1\t15\t45\t75\t20\t70\tToolbar\n"
            "5\t1\t1\t1\t3\t1\t15\t75\t75\t20\t95\tEdit\n"
            "5\t1\t1\t1\t3\t2\t94\t75\t75\t20\t70\tPanel\n"
            "5\t1\t1\t1\t4\t1\t15\t105\t75\t20\t98\tCalendar\n"
        )
        self.assertEqual(
            _line_boxes(tsv, 200, 200), ({"Calendar": (15, 105, 90, 125)}, ("Toolbar",))
        )


if __name__ == "__main__":
    unittest.main()
