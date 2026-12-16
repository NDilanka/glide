"""Drive the virtual pointer in local Chromium with a deterministic frame clock."""

import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "requires Playwright and local Chromium")
class CursorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 960, "height": 680})
        self.addCleanup(self.page.close)
        self.page.context.set_offline(True)
        self.page.set_content("""
            <style>body{margin:0}figure{margin:0;padding:20px;width:800px}
            canvas{display:block;width:100%;height:auto}</style>
            <figure><canvas width="1000" height="500"></canvas></figure>
            <button>Outside</button><input aria-label="Instruction">
        """)
        start = datetime(2024, 1, 1, tzinfo=UTC)
        self.page.clock.install(time=start)
        self.page.clock.pause_at(start + timedelta(seconds=10))
        self.page.add_script_tag(path=Path(__file__).with_name("steer_cursor.js"))
        self.page.evaluate("""() => {
            const figure = document.querySelector('figure');
            const canvas = document.querySelector('canvas');
            window.cursor = installCursor(figure, canvas);
            window.takes = window.insideClicks = window.outsideClicks = 0;
            figure.addEventListener('click', () => insideClicks++);
            document.addEventListener('glide-takeover', () => takes++);
            document.querySelector('button').onclick = () => outsideClicks++;
        }""")

    def position(self):
        # Measure the actual arrow tip in the CSS layout, back in source pixels.
        return self.page.evaluate("""() => {
            const arrow = document.querySelector('.glide-cursor').getBoundingClientRect();
            const canvas = document.querySelector('canvas').getBoundingClientRect();
            return [(arrow.x - canvas.x) * 1000 / canvas.width,
                    (arrow.y - canvas.y) * 500 / canvas.height];
        }""")

    def test_provisional_motion_reverses_from_current_position(self):
        self.page.evaluate("cursor.aim([875,225,925,275])")
        origin = self.position()
        self.page.clock.run_for(112)
        forward = self.position()
        self.assertGreater(forward[0], origin[0] + 25)
        self.assertLess(forward[0], 900)
        self.page.evaluate("cursor.aim([75,225,125,275])")
        self.assertEqual(self.position(), forward)
        self.page.clock.run_for(112)
        self.assertLess(self.position()[0], forward[0] - 25)
        self.page.clock.run_for(1500)
        self.assertAlmostEqual(self.position()[0], 100, delta=0.1)
        self.assertAlmostEqual(self.position()[1], 250, delta=0.1)
        self.assertEqual(self.page.evaluate("insideClicks"), 0)

    def test_clear_stop_and_explicit_resume_discard_stale_targets(self):
        self.page.evaluate("cursor.aim([875,225,925,275])")
        self.page.clock.run_for(96)
        before = self.position()
        self.page.evaluate("cursor.clear()")
        self.page.clock.run_for(200)
        self.assertTrue(self.page.locator(".glide-cursor").is_hidden())
        self.page.evaluate("cursor.aim([75,225,125,275])")
        self.assertEqual(self.position(), before)
        self.page.evaluate("cursor.stop(); cursor.aim([875,225,925,275]);")
        self.page.clock.run_for(1000)
        self.assertEqual(self.position(), before)
        self.assertTrue(self.page.evaluate("cursor.paused"))
        self.page.evaluate("cursor.resume()")
        self.page.clock.run_for(1000)
        self.assertEqual(self.position(), before)
        self.page.evaluate("cursor.aim([75,225,125,275])")
        self.page.clock.run_for(100)
        self.assertLess(self.position()[0], before[0])

    def test_takeover_by_physical_pointer_and_keyboard(self):
        self.page.evaluate("cursor.aim([875,225,925,275])")
        self.page.clock.run_for(96)
        self.page.mouse.move(160, 115)
        self.assertEqual(self.page.evaluate("[takes, cursor.paused]"), [1, True])
        held = self.position()
        self.page.clock.run_for(1000)
        self.assertEqual(self.position(), held)
        self.page.evaluate("cursor.resume(); cursor.aim([75,225,125,275]);")
        self.page.clock.run_for(96)
        self.page.keyboard.press("a")
        self.assertEqual(self.page.evaluate("[takes, cursor.paused]"), [2, True])
        self.assertEqual(self.page.evaluate("insideClicks"), 0)
        self.page.locator("button").click()
        self.assertEqual(self.page.evaluate("outsideClicks"), 1)

    def test_outside_controls_and_escape_preserve_the_referent(self):
        self.page.evaluate("cursor.aim([875,225,925,275])")
        self.page.clock.run_for(100)
        self.page.keyboard.press("Escape")
        self.page.locator("button").click()
        self.page.keyboard.press("Enter")
        self.page.locator("input").fill("circle")
        self.page.locator("input").press("Space")
        self.assertFalse(self.page.evaluate("cursor.paused"))
        self.assertEqual(self.page.evaluate("outsideClicks"), 2)
        self.assertEqual(self.page.evaluate("takes"), 0)
        self.assertEqual(self.page.locator("input").input_value(), "circle ")

    def test_three_distinct_speeds_in_source_coordinates(self):
        positions = []
        for speed in ("slow", "balanced", "fast"):
            # Instant placement gives each trial precisely the same origin.
            self.page.emulate_media(reduced_motion="reduce")
            self.page.evaluate("cursor.aim([80,225,120,275])")
            self.page.emulate_media(reduced_motion="no-preference")
            self.page.evaluate("speed => cursor.speed(speed)", speed)
            self.page.evaluate("cursor.aim([880,225,920,275])")
            self.page.clock.run_for(160)
            positions.append(self.position()[0])
        self.assertLess(positions[0], positions[1] - 25)
        self.assertLess(positions[1], positions[2] - 25)
        self.assertLess(positions[2], 900)

    def test_reduced_motion_places_tip_immediately_and_scales_with_canvas(self):
        self.page.emulate_media(reduced_motion="reduce")
        self.page.evaluate("cursor.aim([875,225,925,275])")
        self.assertAlmostEqual(self.position()[0], 900, delta=0.1)
        self.assertAlmostEqual(self.position()[1], 250, delta=0.1)
        self.page.evaluate("document.querySelector('figure').style.width = '400px'")
        self.page.clock.run_for(100)
        self.page.wait_for_function("""Math.abs(
            document.querySelector('.glide-cursor').parentElement.clientWidth -
            document.querySelector('canvas').clientWidth) < 1""")
        self.assertAlmostEqual(self.position()[0], 900, delta=0.1)
        self.assertAlmostEqual(self.position()[1], 250, delta=0.1)
        self.page.evaluate("cursor.aim([75,225,125,275])")
        self.assertAlmostEqual(self.position()[0], 100, delta=0.1)
        self.assertEqual(self.page.evaluate("insideClicks"), 0)


if __name__ == "__main__":
    unittest.main()
