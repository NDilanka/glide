import unittest

from PIL import Image, ImageDraw

from .harness import PALETTE, VIEWPORT, distribution, locate, score


class MotionTests(unittest.TestCase):
    def test_detector_uses_target_pixels_ignores_decoys_and_rejects_ambiguity(self):
        image = Image.new("RGB", (VIEWPORT["width"], VIEWPORT["height"]))
        draw = ImageDraw.Draw(image)
        draw.ellipse((183, 153, 215, 185), fill=PALETTE["mint"])
        draw.ellipse((345, 181, 377, 213), fill=PALETTE["coral"])
        self.assertEqual(locate(image, PALETTE["mint"]), (199, 169))
        self.assertIsNone(locate(image, PALETTE["amber"]))
        draw.ellipse((420, 240, 452, 272), fill=PALETTE["mint"])
        self.assertIsNone(locate(image, PALETTE["mint"]))

    def test_detector_ignores_target_color_outside_the_field(self):
        image = Image.new("RGB", (VIEWPORT["width"], VIEWPORT["height"]))
        ImageDraw.Draw(image).ellipse((100, 5, 132, 37), fill=PALETTE["amber"])
        self.assertIsNone(locate(image, PALETTE["amber"]))

    def test_receipt_scoring_recomputes_hits_and_refuses_cancelled_input(self):
        event = {
            "trusted": True,
            "x": 130,
            "y": 190,
            "ageMs": 100,
            "target": {"visible": True, "x": 130, "y": 200},
            "hit": True,
        }
        receipt = {"events": [event], "radius": 16, "rendered": event["target"]}
        self.assertEqual(score(receipt, True, "moving", []), ("hit", 100, []))
        self.assertTrue(score(receipt, True, "cancel", [])[2])
        self.assertTrue(score(receipt, True, "moving", ["image"])[2])
        event["x"] = 150
        self.assertEqual(score(receipt, True, "moving", [])[:2], ("miss", 100))
        self.assertTrue(score(receipt, True, "moving", [])[2])

    def test_disappearance_requires_invisible_rendered_target(self):
        receipt = {"events": [], "rendered": {"visible": False}, "radius": 16}
        self.assertEqual(
            score(receipt, False, "disappear", []), ("disappeared", None, [])
        )
        receipt["rendered"]["visible"] = True
        self.assertTrue(score(receipt, False, "disappear", [])[2])

    def test_distribution_handles_empty_and_even_samples(self):
        self.assertIsNone(distribution([]))
        self.assertEqual(
            distribution([30, 10, 20, 40]),
            {
                "count": 4,
                "min": 10,
                "p50": 25,
                "p95": 40,
                "max": 40,
            },
        )


if __name__ == "__main__":
    unittest.main()
