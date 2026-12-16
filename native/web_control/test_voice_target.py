"""Exercise voice target selection in the same isolated Chromium world as Review."""

import unittest
from pathlib import Path
from types import SimpleNamespace

from playwright.sync_api import sync_playwright

from native.web_control.driver import Session, launch
from native.web_control.voice_target import VoiceTargets


class VoiceTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = launch(cls.pw, SimpleNamespace(headless=True, edge=False))
        cls.addClassCleanup(cls.browser.close)

    def open(self, body):
        self.session = Session(self.browser, body.encode(), "Voice target fixture")
        self.addCleanup(self.session.context.close)
        self.frame = self.session.page.frames[-1]
        return self.targets()

    def targets(self):
        return VoiceTargets(self.session.app("snapshot"))

    def test_only_unique_ordinary_buttons_reach_the_provider(self):
        targets = self.open("""
            <button>Calendar</button><input type=button value=Messages>
            <div role=button>View settings</div>
            <button>Tool bar</button><button>Toolbar</button>
            <button>Photos</button><button>PHOTOS</button>
            <button>One choice</button><input aria-label="One choice">
            <button>Catalog</button><a href="#catalog">Catalog</a>
            <button>Sheet</button><button disabled>Sheet</button>
            <button>C</button><button>C++</button>
            <button hidden>Hidden</button><button disabled>Disabled</button>
            <button style="position:absolute;left:-999px">Outside</button>
            <div style="position:relative"><button>Covered</button>
              <span style="position:absolute;inset:0"></span></div>
            <div aria-disabled=true><button>Unavailable</button></div>
            <button aria-label="Go">Delete project</button>
            <button id="sendPayment">Continue</button><button>Buy</button>
            <form><button>Finish</button></form>
            <input type=checkbox aria-label=Toggle><input aria-label=Caption>
            <select aria-label=Color><option>Plum</select>
            <button role=switch>Reduce motion</button>
            <label role=button for=file>Pick a file</label><input id=file type=file>
            <span contenteditable><button>Inside editor</button></span>
        """)
        self.assertEqual(targets.labels, ("Calendar", "Messages", "View settings"))
        self.assertEqual(
            set(targets.ambiguous),
            {"Tool bar", "Toolbar", "Photos", "One choice", "Catalog", "Sheet", "C"},
        )
        for label in (
            *targets.ambiguous,
            "Go",
            "Buy",
            "Toggle",
            "unknown",
            "calendar",
            "",
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                targets.resolve(label, self.session.app("snapshot"))

    def test_geometry_is_bound_and_click_requires_review(self):
        targets = self.open("""
            <style>#calendar {position:absolute;left:24px;top:32px;width:96px;height:30px}</style>
            <button id=calendar onclick="window.clicks++;this.setAttribute('aria-pressed','true')">
              Calendar</button><script>window.clicks=0</script>
        """)
        self.assertEqual(targets.bounds("Calendar"), (24, 32, 96, 30))
        step = targets.resolve("Calendar", self.session.app("snapshot"))
        self.session.prepare(
            [step], self.session.page.evaluate("generation"), targets.state
        )
        self.assertEqual(self.frame.evaluate("window.clicks"), 0)
        self.assertTrue(self.session.page.locator("#run").is_enabled())

        # CSSOM writes bypass a DOM MutationObserver. The current rectangles still
        # invalidate the proposal without counting that motion as a click result.
        self.frame.evaluate("document.styleSheets[0].cssRules[0].style.left='80px'")
        moved = self.session.app("snapshot")
        self.assertEqual(targets.state["revision"], moved["revision"])
        self.assertEqual(targets.state["rows"], moved["rows"])
        self.assertNotEqual(
            targets.bounds("Calendar"), VoiceTargets(moved).bounds("Calendar")
        )
        with self.assertRaisesRegex(ValueError, "Application changed"):
            targets.resolve("Calendar", moved)
        self.session.page.locator("#run").click()
        self.session.tick()
        self.assertEqual(self.frame.evaluate("window.clicks"), 0)

        targets = self.targets()
        step = targets.resolve("Calendar", self.session.app("snapshot"))
        self.session.prepare(
            [step], self.session.page.evaluate("generation"), targets.state
        )
        self.assertEqual(self.frame.evaluate("window.clicks"), 0)
        self.session.page.locator("#run").click()
        self.session.tick()
        self.assertEqual(self.frame.evaluate("window.clicks"), 1)
        self.assertIn("Completed", self.session.page.locator("#review").inner_text())

    def test_reverted_state_and_replacement_expire_a_proposal(self):
        targets = self.open("<button>View details</button>")
        button = self.frame.get_by_role("button")
        button.evaluate("b=>{b.disabled=true; b.disabled=false}")
        after = self.session.app("snapshot")
        self.assertEqual(targets.state["buttons"], after["buttons"])
        with self.assertRaisesRegex(ValueError, "Application changed"):
            targets.resolve("View details", after)
        targets = self.targets()
        button.evaluate("b=>b.replaceWith(b.cloneNode(true))")
        with self.assertRaisesRegex(ValueError, "Application changed"):
            targets.resolve("View details", self.session.app("snapshot"))

    def test_practice_journal_changes_through_reviewed_buttons(self):
        targets = self.open(Path(__file__).with_name("desk.html").read_text())
        self.assertEqual(targets.labels, ("Menu", "Toolbar"))
        for label in ("Toolbar", "Bold", "Italic", "Center text", "Menu"):
            targets = self.targets()
            step = targets.resolve(label, self.session.app("snapshot"))
            self.session.prepare(
                [step], self.session.page.evaluate("generation"), targets.state
            )
            self.assertEqual(targets.state, self.session.app("snapshot"))
            self.session.page.locator("#run").click()
            self.session.tick()
            self.assertIn(
                "Completed", self.session.page.locator("#review").inner_text()
            )
        style = self.frame.locator("#note").evaluate(
            "e=>[e.style.fontWeight,e.style.fontStyle,e.style.textAlign]"
        )
        self.assertEqual(style, ["bold", "italic", "center"])
        self.assertEqual(self.targets().labels, ("Menu", "Toolbar"))
        self.frame.get_by_label("Paper color").select_option("Mist")
        self.assertEqual(
            self.frame.locator("article").get_attribute("data-paper"), "Mist"
        )
        self.frame.get_by_label("Notes", exact=True).fill("Two words")
        self.assertEqual(self.frame.locator("output").inner_text(), "2 words")

    def test_limit_applies_to_blocked_and_selectable_grammar_together(self):
        names = [f"Item {i}" for i in range(48)] + ["Duplicate", "Duplicate"]
        with self.assertRaisesRegex(ValueError, "48"):
            self.open("".join(f"<button>{name}</button>" for name in names))


if __name__ == "__main__":
    unittest.main()
