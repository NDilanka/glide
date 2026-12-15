"""Verify the desktop with Chromium and Glide's pixel grounding.

Set GLIDE_TESSDATA to use the warmed production OCR engine.
"""

import io
import os
import sys
import unittest
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "browser"))
from ground import infer

DESKTOP = Path(__file__).with_name("desktop.html").resolve().as_uri()
VIEWPORT = {"width": 900, "height": 600}


class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = None
        if tessdata := os.environ.get("GLIDE_TESSDATA"):
            import tesserocr

            os.environ["OMP_THREAD_LIMIT"] = "1"
            cls.engine = tesserocr.PyTessBaseAPI(
                path=tessdata,
                lang="eng",
                oem=tesserocr.OEM.LSTM_ONLY,
                psm=tesserocr.PSM.SPARSE_TEXT,
            )
            cls.addClassCleanup(cls.engine.End)
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.context = self.browser.new_context(
            accept_downloads=True, offline=True, viewport=VIEWPORT
        )
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.requests = []
        self.page.on("pageerror", self.errors.append)
        self.page.on("request", lambda request: self.requests.append(request.url))

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.assertFalse(
            any(url.startswith(("http:", "https:")) for url in self.requests)
        )

    def open(self, seed):
        self.page.goto(f"{DESKTOP}?seed={seed}")
        self.assertEqual(self.receipt()["seed"], seed)
        self.assertEqual(self.receipt()["clicks"], [])
        self.assertIsNone(self.receipt()["focus"])

    def receipt(self):
        return self.page.evaluate("window.receipt()")

    def point(self, label):
        with Image.open(io.BytesIO(self.page.screenshot())) as screenshot:
            image = screenshot.convert("RGB")
        self.assertEqual(image.size, (900, 600))
        header = {**VIEWPORT, "instruction": label}
        result = infer(header, image.tobytes(), worker=None, engine=self.engine)
        self.assertEqual(
            result["status"], "match", f"Could not ground {label}: {result}"
        )
        return result["point"]

    def click(self, label):
        point = self.point(label)
        self.page.mouse.click(*point)
        return point

    def assert_clicks(self, points, targets, app):
        clicks = self.receipt()["clicks"]
        self.assertEqual([click["target"] for click in clicks], targets)
        self.assertEqual([click["app"] for click in clicks], [app] * len(clicks))
        self.assertEqual([[click["x"], click["y"]] for click in clicks], points)
        times = [click["t"] for click in clicks]
        self.assertGreaterEqual(times[0], 0)
        self.assertEqual(times, sorted(times))

    def test_seeded_archive_through_pixels(self):
        layouts = set()
        for seed in range(4):
            with self.subTest(seed=seed):
                self.open(seed)
                before = self.receipt()
                points = [
                    self.click(label)
                    for label in ("Files", "Reports", "Atlas", "Archive")
                ]
                layouts.add(tuple(map(tuple, points)))
                after = self.receipt()
                expected = [
                    dict(file, folder="archive") if file["id"] == "atlas" else file
                    for file in before["files"]
                ]
                self.assertEqual(after["files"], expected)
                self.assertEqual(after["notes"], before["notes"])
                self.assertEqual(after["downloads"], [])
                self.assertEqual(after["focus"], "files")
                self.assert_clicks(
                    points,
                    ["launch-files", "folder-reports", "file-atlas", "archive-file"],
                    "files",
                )
                self.page.locator('[data-target="folder-archive"]').click()
                self.assertTrue(
                    self.page.locator('[data-target="file-atlas"]').is_visible()
                )
        self.assertEqual(len(layouts), 4)

    def test_seeded_pin_through_pixels(self):
        layouts = set()
        for seed in range(4):
            with self.subTest(seed=seed):
                self.open(seed)
                before = self.receipt()
                points = [self.click(label) for label in ("Notes", "Coral", "Pin")]
                layouts.add(tuple(map(tuple, points)))
                after = self.receipt()
                expected = [
                    dict(note, pinned=True) if note["id"] == "coral" else note
                    for note in before["notes"]
                ]
                self.assertEqual(after["notes"], expected)
                self.assertEqual(after["files"], before["files"])
                self.assertEqual(after["downloads"], [])
                self.assertEqual(after["focus"], "notes")
                self.assert_clicks(
                    points, ["launch-notes", "note-coral", "pin-note"], "notes"
                )
        self.assertEqual(len(layouts), 4)

    def test_seeded_download_through_pixels(self):
        layouts = set()
        for seed in range(4):
            with self.subTest(seed=seed):
                self.open(seed)
                before = self.receipt()
                points = [self.click(label) for label in ("Browser", "Lemon")]
                self.assertTrue(self.page.get_by_role("dialog").is_visible())
                self.page.get_by_role("dialog").wait_for(state="hidden")
                with self.page.expect_download() as download:
                    points.append(self.click("Save"))
                layouts.add(tuple(map(tuple, points)))
                self.assertEqual(download.value.suggested_filename, "lemon.txt")
                self.assertEqual(download.value.path().read_bytes(), b"Lemon report\n")
                after = self.receipt()
                self.assertEqual(
                    after["downloads"],
                    [{"filename": "lemon.txt", "content": "Lemon report\n"}],
                )
                self.assertEqual(after["notes"], before["notes"])
                self.assertEqual(after["files"], before["files"])
                self.assertEqual(after["focus"], "browser")
                self.assert_clicks(
                    points, ["launch-browser", "page-lemon", "save-download"], "browser"
                )
                self.assertGreaterEqual(
                    after["clicks"][2]["t"] - after["clicks"][1]["t"], 400
                )
        self.assertEqual(len(layouts), 4)

    def by_target(self, target):
        return self.page.locator(f'[data-target="{target}"]')

    def test_loading_prevents_an_early_click_from_saving(self):
        self.page.clock.install(time=0)
        self.page.clock.pause_at(1000)
        self.open(1)
        for target in ("launch-browser", "page-lemon"):
            self.by_target(target).click()
        dialog = self.page.get_by_role("dialog")
        self.assertTrue(dialog.is_visible())
        self.assertEqual(self.by_target("save-download").count(), 0)
        self.page.mouse.click(805, 308)
        self.page.clock.run_for(399)
        self.assertTrue(dialog.is_visible())
        self.assertEqual(self.receipt()["downloads"], [])
        self.assertEqual(self.receipt()["clicks"][-1]["target"], "stray")
        self.page.clock.run_for(1)
        self.assertFalse(dialog.is_visible())
        self.assertTrue(self.by_target("save-download").is_visible())
        self.assertEqual(self.receipt()["downloads"], [])

    def test_wrong_targets_have_distinct_effects(self):
        self.open(2)
        for target in (
            "launch-files",
            "folder-reports",
            "file-cedar",
            "archive-file",
            "launch-notes",
            "note-fern",
            "pin-note",
            "launch-browser",
            "page-mocha",
        ):
            self.by_target(target).click()
        self.page.get_by_role("dialog").wait_for(state="hidden")
        with self.page.expect_download() as download:
            self.by_target("save-download").click()
        self.assertEqual(download.value.suggested_filename, "mocha.txt")
        self.assertEqual(download.value.path().read_bytes(), b"Mocha report\n")
        state = self.receipt()
        self.assertEqual(
            {file["id"]: file["folder"] for file in state["files"]},
            {
                "atlas": "reports",
                "cedar": "archive",
                "delta": "reports",
                "april": "invoices",
                "index": "archive",
            },
        )
        self.assertEqual(
            [note["id"] for note in state["notes"] if note["pinned"]], ["fern"]
        )
        self.assertEqual(
            state["downloads"],
            [{"filename": "mocha.txt", "content": "Mocha report\n"}],
        )

    def test_drag_focus_minimize_close_and_restore(self):
        self.open(0)
        before = self.receipt()
        self.by_target("launch-files").click()
        self.by_target("launch-notes").click()
        self.assertEqual(self.receipt()["focus"], "notes")
        # The first titlebar remains exposed above the second overlapping window.
        position = before["windows"]["files"]
        x, y = position["x"] + 220, position["y"] + 9
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(x + 40, y + 36, steps=4)
        self.page.mouse.up()
        moved = self.receipt()
        self.assertEqual(moved["focus"], "files")
        self.assertEqual(
            (moved["windows"]["files"]["x"], moved["windows"]["files"]["y"]),
            (position["x"] + 40, position["y"] + 36),
        )
        self.by_target("minimize-files").click()
        self.assertTrue(self.receipt()["windows"]["files"]["minimized"])
        self.assertEqual(self.receipt()["focus"], "notes")
        self.by_target("dock-files").click()
        self.assertFalse(self.receipt()["windows"]["files"]["minimized"])
        self.assertEqual(self.receipt()["focus"], "files")
        self.by_target("close-files").click()
        self.assertFalse(self.receipt()["windows"]["files"]["open"])
        self.assertEqual(self.receipt()["focus"], "notes")
        self.by_target("show-desktop").click()
        self.assertIsNone(self.receipt()["focus"])
        self.assertTrue(self.receipt()["windows"]["notes"]["minimized"])
        self.page.mouse.click(886, 400)
        after = self.receipt()
        self.assertEqual(after["files"], before["files"])
        self.assertEqual(after["notes"], before["notes"])
        self.assertEqual(after["downloads"], [])
        self.assertEqual(after["clicks"][-1]["target"], "stray")
        self.assertEqual(after["clicks"][-1]["x"], 886)

    def test_static_pixels_and_read_only_receipt(self):
        self.open(3)
        screenshot = self.page.screenshot()
        self.page.wait_for_timeout(500)
        self.assertEqual(self.page.screenshot(), screenshot)
        self.assertTrue(
            self.page.evaluate("""() => {
            const snapshot = window.receipt();
            snapshot.files[0].folder = 'bogus';
            const descriptor = Object.getOwnPropertyDescriptor(window, 'receipt');
            return !descriptor.writable && !descriptor.configurable && !descriptor.enumerable
                    && window.receipt().files[0].folder === 'reports';
        }""")
        )


if __name__ == "__main__":
    unittest.main()
