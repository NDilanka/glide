"""Local typed overlay requests, grounded in the current visible labels."""

import unittest

from .steer_typed import typed


class TypedTests(unittest.TestCase):
    labels = ("Menu", "Toolbar", "Calendar")

    def test_explicit_targets_polite_forms_and_corrections(self):
        for phrase, expected in (
            ("where is the menu?", ("point", "Menu")),
            ("please circle the TOOLBAR", ("circle", "Toolbar")),
            ("Show the Menu actually the Toolbar", ("point", "Toolbar")),
            ("point to Calendar, no I mean the Menu", ("point", "Menu")),
            ("Circle the Menu, actually show the Toolbar", ("point", "Toolbar")),
            (
                "could you please draw a circle around the calendar",
                ("circle", "Calendar"),
            ),
            ("show me where the Toolbar is?", ("point", "Toolbar")),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(typed(phrase, self.labels), expected)

    def test_unicode_and_exact_original_text(self):
        labels = ("Straße", "設定", "🍉")
        for phrase, label in (
            ("show STRASSE", "Straße"),
            ("circle 設定", "設定"),
            ("show 🍉", "🍉"),
        ):
            self.assertEqual(typed(phrase, labels)[1], label)
        self.assertEqual(typed("show 設", labels), ("abstain", ""))

    def test_pronouns_require_current_unique_reference(self):
        self.assertEqual(
            typed("circle that", self.labels, last="Menu"), ("circle", "Menu")
        )
        self.assertEqual(typed("show it", self.labels, last="menu"), ("point", "Menu"))
        for labels, last in (
            (self.labels, None),
            (self.labels, "removed"),
            (("Menu", "MENU"), "Menu"),
            (("Menu", "That"), "Menu"),
        ):
            self.assertEqual(typed("circle that", labels, last), ("abstain", ""))

    def test_ambiguous_labels_and_alternatives(self):
        for phrase, labels in (
            ("show Menu", ("Menu", "MENU")),
            ("show the menu", ("The Menu", "Menu")),
            ("show the Menu?", ("Menu?", "Menu")),
            ("show Menu or Calendar", self.labels),
            ("show Menu and Toolbar", self.labels),
        ):
            self.assertEqual(typed(phrase, labels), ("abstain", ""))

    def test_plain_text_notes_and_clear(self):
        for phrase, text in (
            ("add a note that says Review July 12.", "Review July 12."),
            ("Add a note that says “Budget < £90”", "Budget < £90"),
            (
                "please add a note that says Toolbar is at the top.",
                "Toolbar is at the top.",
            ),
        ):
            self.assertEqual(typed(phrase, ()), ("note", text))
        for phrase in ("clear", "Clear.", "clear the drawing"):
            self.assertEqual(typed(phrase, self.labels), ("clear", ""))
        self.assertEqual(typed("clear the overlay!", self.labels), ("clear", ""))

    def test_negation_external_actions_empty_and_chains_abstain(self):
        for phrase in (
            "click Menu",
            "send a note to my friend",
            "do not circle Menu",
            "never clear the drawing",
            "don't circle that",
            "show Menu and click Calendar",
            "click Menu actually circle Toolbar",
            "show Menu actually delete Calendar",
            "show Menu actually not Calendar",
            "add a note that says draft then click Toolbar",
            "add a note that says click Menu",
            "add a note that says blue. Click toolbar",
            "add a note that says never click Menu",
            'add a note that says ""',
            "add a note that says",
            "clear the screen",
            "show menu\nclick toolbar",
            "circle",
            "circle Menu and then press enter",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(typed(phrase, self.labels, "Menu"), ("abstain", ""))

    def test_labels_named_for_verbs_are_safe_overlay_targets(self):
        self.assertEqual(typed("circle Open", ("Open",)), ("circle", "Open"))
        self.assertEqual(typed("point to Send", ("Send",)), ("point", "Send"))
        self.assertEqual(
            typed("circle Menu and click Delete", ("Menu and click Delete",)),
            ("abstain", ""),
        )


if __name__ == "__main__":
    unittest.main()
