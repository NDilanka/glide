"""Linux-executable protocol and synthetic pixel tests. No capture API is used."""

import base64
import io
import unittest

from PIL import Image
from ask import Session


def fixture_png(color, size=(480, 328)):
    image = Image.new("RGB", size, (240, 240, 240))
    image.paste(color, (60, 100, 420, 210))
    out = io.BytesIO()
    image.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.target = {"nonce": "fixture", "pid": 42, "window": 58}
        self.s = Session("fixture", 42, lambda: self.now)
        self.send("bind")

    def send(self, op, **fields):
        return self.s.receive({"target": self.target, "op": op, "id": 1, "started_ns": int(self.now * 1e9), "permitted": True,
                               "visible": True, "geometry": [-700, 20, 480, 328, 2], **fields})

    def test_color_and_geometry(self):
        for n, (color, expected) in enumerate([((25, 76, 224), "blue"), ((235, 101, 20), "orange"),
                                              ((120, 120, 120), "uncertain")], 1):
            self.send("begin", id=n)
            frame = self.send("frame", id=n, png=fixture_png(color))
            self.assertEqual(frame.color(), expected)
            self.assertEqual(frame.origin, (-700, 20))
            self.assertEqual((frame.width, frame.height, frame.source_scale), (480, 328, 2))
            self.assertEqual(len(frame.rgb), 480 * 328 * 3)

    def test_replay_and_sticky_stop(self):
        self.send("begin")
        self.send("stop")
        with self.assertRaises(ValueError):
            self.send("frame", png="discard")
        with self.assertRaises(ValueError):
            self.send("begin", id=2)
        self.send("resume")
        with self.assertRaises(ValueError):
            self.send("begin", id=1)
        self.send("resume")
        self.send("begin", id=3)
        self.send("frame", id=3, png=fixture_png((25, 76, 224)))
        with self.assertRaises(ValueError):
            self.send("frame", id=3, png="discard")

    def test_wrong_identity_geometry_permission_and_visibility(self):
        for field in ({"target": {**self.target, "window": 91}}, {"target": {**self.target, "pid": 8}},
                      {"target": {**self.target, "nonce": "replaced"}},
                      {"geometry": [10, 20, 480, 328, 2]}, {"geometry": [-700, 20, 480, 328, 1]},
                      {"permitted": False}, {"visible": False}):
            with self.subTest(field=field):
                self.setUp()
                self.send("begin")
                with self.assertRaises(ValueError):
                    self.send("frame", png="discard", **field)
                self.assertTrue(self.s.paused)
                self.assertIsNone(self.s.pending)

    def test_timeout_and_wrong_pixel_dimensions(self):
        with self.assertRaises(ValueError):
            self.send("begin", started_ns=1)
        self.send("resume")
        self.send("begin")
        self.now += 6
        with self.assertRaises(ValueError):
            self.send("frame", png="discard")
        self.send("resume")
        self.send("begin", id=2)
        with self.assertRaises(ValueError):
            self.send("frame", id=2, png=fixture_png((25, 76, 224), (240, 328)))


if __name__ == "__main__":
    unittest.main()
