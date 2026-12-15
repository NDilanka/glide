"""Run with Python 3 and Playwright's Chromium installed."""

import json
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

QUEUE_URL = Path(__file__).with_name("queue.html").resolve().as_uri()
TITLES = ("Atlas", "Coral", "Lemon", "River")
VIEWPORT = {"width": 900, "height": 600}


class DownloadQueueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context(
            accept_downloads=True, offline=True, viewport=VIEWPORT
        )
        self.addCleanup(context.close)
        self.page = context.new_page()
        self.external_requests = []
        self.errors = []
        self.page.on("request", self.record_external_request)
        self.page.on("pageerror", self.errors.append)

    def tearDown(self):
        self.assertEqual(self.external_requests, [])
        self.assertEqual(self.errors, [])

    def record_external_request(self, request):
        if request.url.startswith(("http:", "https:")):
            self.external_requests.append(request.url)

    def receipt(self):
        return self.page.evaluate("window.receipt()")

    def open_queue(self, seed):
        self.page.goto(f"{QUEUE_URL}?seed={seed}")

    def wait_until_ready(self):
        self.page.get_by_role("button", name="Export receipt").wait_for()

    def test_loading_masks_queue_and_records_early_click(self):
        self.page.clock.install(time=0)
        self.page.clock.pause_at(1000)
        self.open_queue(9)
        dialog = self.page.get_by_role("dialog", name="Preparing downloads")
        self.assertTrue(dialog.is_visible())
        self.assertEqual(self.page.get_by_role("button").count(), 0)
        self.assertEqual(self.receipt(), {"seed": 9, "ready_ms": None, "clicks": []})

        self.page.mouse.click(450, 310)
        self.page.clock.run_for(349)
        self.assertTrue(dialog.is_visible())
        self.assertIsNone(self.receipt()["ready_ms"])

        self.page.clock.run_for(1)
        self.assertFalse(dialog.is_visible())
        receipt = self.receipt()
        (early_click,) = receipt["clicks"]
        self.assertEqual(
            (early_click["slug"], early_click["x"], early_click["y"]), (None, 450, 310)
        )
        self.assertGreaterEqual(early_click["at_ms"], 0)
        self.assertLess(early_click["at_ms"], receipt["ready_ms"])
        self.assertGreaterEqual(receipt["ready_ms"], 350)
        self.assertEqual(self.page.get_by_role("button").count(), 5)

    def test_all_seeds_have_unique_orders_and_fit_viewport(self):
        orders = set()
        for seed in range(24):
            with self.subTest(seed=seed):
                self.open_queue(seed)
                self.wait_until_ready()
                order = tuple(self.page.locator("button.download").all_text_contents())
                self.assertCountEqual(order, TITLES)
                self.assertNotIn(order, orders)
                orders.add(order)
                for title in TITLES:
                    self.assertEqual(
                        self.page.get_by_text(title, exact=True).count(), 1
                    )
                    button = self.page.get_by_role("button", name=title, exact=True)
                    self.assertTrue(button.is_enabled())
                    self.assertTrue(button.is_visible())
                    self.assertEqual(
                        button.evaluate("button => button.children.length"), 0
                    )

                dimensions = self.page.evaluate("""() => ({
                    width: document.documentElement.scrollWidth,
                    height: document.documentElement.scrollHeight,
                })""")
                self.assertEqual(dimensions, VIEWPORT)
                receipt = self.receipt()
                self.assertEqual(receipt["seed"], seed)
                self.assertGreaterEqual(receipt["ready_ms"], 350)
                self.assertEqual(receipt["clicks"], [])

    def test_native_downloads_and_exported_receipt(self):
        seed = 14
        self.open_queue(seed)
        self.wait_until_ready()
        self.page.mouse.click(10, 10)

        for title in TITLES:
            button = self.page.get_by_role("button", name=title, exact=True)
            bounds = button.bounding_box()
            x = round(bounds["x"] + bounds["width"] / 2)
            y = round(bounds["y"] + bounds["height"] / 2)
            slug = title.lower()
            with self.page.expect_download() as item:
                self.page.mouse.click(x, y)
            self.assertEqual(item.value.suggested_filename, f"{slug}-{seed}.txt")
            self.assertEqual(
                item.value.path().read_bytes(),
                f"Glide receipt {seed} {slug}\n".encode(),
            )
            click = self.receipt()["clicks"][-1]
            self.assertEqual((click["slug"], click["x"], click["y"]), (slug, x, y))

        self.assertEqual(
            self.page.get_by_role("status").inner_text(), "Download started"
        )
        scored_receipt = self.receipt()
        clicks = scored_receipt["clicks"]
        self.assertEqual(
            [click["slug"] for click in clicks],
            [None, "atlas", "coral", "lemon", "river"],
        )
        self.assertEqual((clicks[0]["x"], clicks[0]["y"]), (10, 10))
        timestamps = [click["at_ms"] for click in clicks]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertGreaterEqual(timestamps[0], scored_receipt["ready_ms"])

        with self.page.expect_download() as item:
            self.page.get_by_role("button", name="Export receipt").click()
        self.assertEqual(item.value.suggested_filename, f"glide-receipt-{seed}.json")
        self.assertEqual(json.loads(item.value.path().read_text()), scored_receipt)
        self.assertEqual(self.receipt(), scored_receipt)

        self.open_queue(seed)
        self.wait_until_ready()
        self.assertEqual(self.receipt()["clicks"], [])


if __name__ == "__main__":
    unittest.main()
