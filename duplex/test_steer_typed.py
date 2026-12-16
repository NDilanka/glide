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

    def test_natural_requests_keep_drawing_verb_after_correction(self):
        for phrase, kind in (
            ("Would you mind circling the Calendar for me?", "circle"),
            ("Can I ask you to circle Menu? Sorry, Calendar.", "circle"),
            ("Circle Menu. On second thought, point at Calendar.", "point"),
            ("In this window, can you show the tab called Calendar?", "point"),
            ("I am trying to find Calendar. Please show it to me.", "point"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(typed(phrase, self.labels), (kind, "Calendar"))

    def test_directed_questions_repairs_and_requested_shape(self):
        for words, expected in (
            (
                "Would you mind drawing a circle on the Menu tile when you can?",
                ("circle", "Menu"),
            ),
            (
                "I would like to know where the Calendar is in this window",
                ("point", "Calendar"),
            ),
            ("Show me which one reads Toolbar", ("point", "Toolbar")),
            (
                "Circle Menu. Scratch that, could you point me toward Toolbar instead?",
                ("point", "Toolbar"),
            ),
            ("Circle Calendar, oops I meant Menu.", ("circle", "Menu")),
            ("I want to know where Calendar", ("abstain", "")),
            ("Find Menu, scratch that, Toolbar", ("abstain", "")),
            ("Find Menu, I was looking for Calendar.", ("abstain", "")),
            ("Show Menu. Make it Calendar.", ("abstain", "")),
            ("Could you do me a favor and click Menu?", ("abstain", "")),
            ("I'd appreciate it if you could circle Menu or Calendar", ("abstain", "")),
            ("Could you find Menu? I meant to ask for open Toolbar.", ("abstain", "")),
        ):
            with self.subTest(words=words):
                self.assertEqual(typed(words, self.labels), expected)

    def test_literal_names_compete_with_every_optional_noun_modifier(self):
        for words, literal in (
            ("Show whatever is marked Menu", "Whatever Is Marked Menu"),
            ("Locate the Menu card when you can", "Menu Card When You Can"),
            ("Locate the Menu card when you can", "Menu Card"),
            ("Show Menu. Oops I meant Calendar instead.", "Calendar Instead"),
            ("Find Menu oops I meant Toolbar", "Menu Oops I Meant Toolbar"),
        ):
            with self.subTest(words=words, literal=literal):
                self.assertEqual(typed(words, (*self.labels, literal)), ("abstain", ""))

    def test_flexible_grammar_cannot_guess_a_spelling_or_hide_a_collision(self):
        for request, labels in (
            ("Do you know where Tool Bar is?", ("Toolbar",)),
            ("Where can I see A-B?", ("A B",)),
            ("Find the menu button", ("Menu", "Menu Button")),
            ("Locate the link called Menu", ("Link called Menu", "Menu")),
            ("I am looking for the menu", ("Menu",)),
            ("Do you see where the menu is?", ("Menu Is", "Menu")),
            ("Guide me to the menu for me", ("Menu For Me", "Menu")),
            ("Locate the button", ("The",)),
            ("I was asked to show Menu. Where is it?", ("Menu",)),
            ("May I ask you to show it?", ("It",)),
            (
                "Locate Menu actually Toolbar",
                ("Menu", "Toolbar", "Menu Actually Toolbar"),
            ),
        ):
            with self.subTest(request=request):
                self.assertEqual(typed(request, labels), ("abstain", ""))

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
