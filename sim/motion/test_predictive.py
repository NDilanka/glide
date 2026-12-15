import math
import unittest

from PIL import Image, ImageDraw

from .harness import PALETTE, VIEWPORT
from .predictive import Sample, predict, sample_pixels


class PredictorTests(unittest.TestCase):
    def test_stable_motion_uses_recent_observed_time_and_caps_the_lead(self):
        samples = [Sample((120, 150), 0), Sample((140, 150), 0.05), Sample((160, 150), 0.1)]
        self.assertEqual(predict(samples, 0.12), ((166, 150), "bounded-lead", 6.0))
        self.assertEqual(predict(samples, 0.1), ((160, 150), "fresh-center", 0))
        self.assertEqual(predict(samples, 0.20)[:2], (None, "stale"))
        self.assertEqual(predict(samples, 0.09)[:2], (None, "stale"))

    def test_direction_changes_repeated_frames_and_discontinuities(self):
        for points, expected in [
            ([(150, 160), (172, 160), (162, 160)], "unstable-direction"),
            ([(150, 160), (150, 160), (150, 160)], "unstable-direction"),
            ([(150, 160), (160, 160), (175, 200)], "unstable-direction"),
            ([(150, 160), (162, 160), (490, 190)], "discontinuity"),
        ]:
            with self.subTest(expected=expected):
                samples = [Sample(p, t * 0.05) for t, p in enumerate(points)]
                point, reason, lead = predict(samples, 0.12)
                self.assertEqual(reason, expected)
                self.assertEqual(lead, 0)
                self.assertEqual(point, None if expected == "discontinuity" else points[-1])

    def test_recent_occlusion_requires_clean_history(self):
        for hazard in (Sample(None, 0.05), Sample((130, 160), 0.05, crowded=True)):
            samples = [Sample((125, 160), 0), hazard, Sample((135, 160), 0.1)]
            self.assertEqual(predict(samples, 0.12)[:2], (None, "ambiguous-track"))

    def test_crowding_detected_even_when_decoy_is_partially_occluded(self):
        image = Image.new("RGB", tuple(VIEWPORT[k] for k in ("width", "height")))
        draw = ImageDraw.Draw(image)
        draw.ellipse((180, 155, 212, 187), fill=PALETTE["mint"])
        draw.ellipse((180, 150, 212, 182), fill=PALETTE["amber"])
        sample = sample_pixels(image, "amber", 0.1)
        self.assertTrue(sample.crowded)
        self.assertIsNotNone(sample.point)
        self.assertIsNone(predict([sample], 0.12)[0])

    def test_diagonal_projection_is_bounded_after_integer_rounding(self):
        for dx in range(-16, 17):
            for dy in range(-16, 17):
                samples = [Sample((300 + i * dx, 200 + i * dy), i * .04) for i in range(3)]
                point, _, lead = predict(samples, .11)
                self.assertLessEqual(lead, 6.5)
                self.assertAlmostEqual(lead, math.dist(point, samples[-1].point))


if __name__ == "__main__":
    unittest.main()
