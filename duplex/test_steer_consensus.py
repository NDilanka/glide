"""Decision-table regressions for final highlight evidence, independent of ASR weights."""

import unittest

from .steer_consensus import corroborate, decide


class ConsensusTests(unittest.TestCase):
    labels = ("Print Queue", "Atlas", "Map View", "Queue", "Preferences", "Settings")

    def test_two_decoders_and_an_unrestricted_request_required(self):
        for scene, free, whisper, choice in (
            ("Find Atlas", "", "", ""),
            ("", "Find Atlas", "", ""),
            ("Find Atlas", "Atlas", "", ""),
            ("Atlas", "Find Atlas", "", "Atlas"),
            ("Find Atlas", "Where is Atlas?", "", "Atlas"),
            ("Find Atlas", "", "Please locate Atlas.", "Atlas"),
            ("", "Atlas", "Where is Atlas?", "Atlas"),
            ("", "Find Atlas", "Show me Atlas", "Atlas"),
            ("Atlas", "Atlas", "Atlas", ""),
        ):
            with self.subTest(scene=scene, free=free, whisper=whisper):
                self.assertEqual(decide(scene, free, whisper, self.labels), choice)

    def test_disagreement_and_unrestricted_nonrequests_veto(self):
        for free, whisper in (
            ("where is Settings", ""),
            ("show the fridge", ""),
            ("We discussed the print queue", "Find Print Queue"),
            ("where is atlas", "where is Print Queue"),
            ("find Print Queue", "show the printer"),
            ("print queue maybe", ""),
            ("[unk] print queue", "find Print Queue"),
            ("find Print Queue", "Find print or queue"),
        ):
            with self.subTest(free=free, whisper=whisper):
                self.assertEqual(
                    decide("show Print Queue", free, whisper, self.labels), ""
                )

    def test_uncertain_clause_before_repair_cannot_be_ignored(self):
        for prior in (
            "an offscreen printer",
            "never open Atlas",
            "the queue and then press submit",
        ):
            scene = f"find {prior} actually Atlas"
            self.assertEqual(decide(scene, "find Atlas", "show Atlas", self.labels), "")
        self.assertEqual(
            decide("Find Queue actually", "find Queue", "", self.labels), ""
        )

    def test_repairs_preserve_the_last_unique_target(self):
        for scene, free in (
            ("show the Queue actually the Map View", "show me Mapview"),
            ("please show the Queue no I mean find Atlas", "Where is the Atlas?"),
            (
                "show the actually the print queue",
                "please show me where print queue is",
            ),
        ):
            with self.subTest(scene=scene):
                self.assertTrue(decide(scene, free, "", self.labels))
        self.assertEqual(
            decide("show Queue actually Atlas", "find Queue", "", self.labels), ""
        )

    def test_polite_directed_requests_and_repairs(self):
        for phrase in (
            "Would you mind pointing out the Atlas for me?",
            "Do you mind showing me where the Atlas is?",
            "Could you point me to Atlas please?",
            "Where do I find the Queue? Oh sorry, I meant Atlas.",
            "Find Queue for me, no wait, point at the Atlas please.",
            "Tell me where Queue is. Actually, I meant Atlas.",
            "Please help me locate the Queue. Make that Atlas.",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(
                    corroborate(phrase, phrase, phrase, "", self.labels),
                    ("final", "Atlas"),
                )

    def test_embedded_and_spatial_questions_ground_the_entire_subject(self):
        labels = ("Files", "Library", "It Reads Files", "Reports", "Reports")
        for words, expected in (
            ("Where in this window could I see the files?", "Files"),
            ("Would you tell me where I can find Library?", "Library"),
            ("Show me where it reads Library.", "Library"),
            ("Show me where it reads Files.", ""),
            ("Where on the page are Reports?", ""),
            ("Where on my phone are Files?", ""),
            ("Do not tell me where I can find Library.", ""),
            ("Show me where it reads private Library.", ""),
            ("Show me where it reads Files and click Library.", ""),
            ("I told him where in this window he could see Library.", ""),
            ("Where can I see Library? Wait, I was thinking of Files.", "Files"),
            ("Where can I see Library? Wait, I was thinking of Reports.", ""),
            ("I was thinking of Library.", ""),
        ):
            with self.subTest(words=words):
                self.assertEqual(
                    corroborate(words, words, words, "", labels),
                    ("final", expected) if expected else ("clear", ""),
                )

    def test_polite_wrappers_preserve_ambiguity_negation_and_whole_subjects(self):
        labels = ("Inbox", "Inbox For Me", "List", "Inbox Actually List")
        for phrase in (
            "Locate the Inbox for me",
            "Would you mind opening Inbox?",
            "Would you mind locating the private inbox?",
            "She wouldn't mind locating Inbox",
            "Emma asked would you mind locating Inbox",
            "Where do I find my Inbox?",
            "Find the Wait List",
            "Locate Inbox actually List",
            "Find an absent place. No wait, List.",
            "Locate the List, no way Inbox",
            "Find List for me. Oh sorry, don't show Inbox.",
            "Find List for me. Oh sorry, highlight either Inbox or List.",
            "Show List. Actually I meant open Inbox.",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(
                    corroborate(phrase, phrase, phrase, "", labels), ("clear", "")
                )

    def test_correction_cannot_hide_a_competing_veto(self):
        phrase = "Could you locate profiles? No wait, inbox."
        for competing in (
            "could you locate profiles no way inbox",
            "could you locate profiles no wait delete inbox",
            "could you locate profiles no wait profiles or inbox",
        ):
            with self.subTest(competing=competing):
                self.assertEqual(
                    corroborate(
                        phrase, competing, phrase, "Inbox", ("Profiles", "Inbox")
                    ),
                    ("clear", ""),
                )

    def test_exact_segmentation_initialisms_and_spoken_spelling(self):
        for label, scene, free in (
            ("Print Queue", "find print queue", "Where is printqueue?"),
            ("MapView", "show the map view", "Please point to map-view."),
            ("API", "locate api", "Show me A.P.I."),
            ("Straße", "find straße", "Where is STRASSE?"),
        ):
            self.assertEqual(decide(scene, free, "", (label,)), label)
        self.assertEqual(decide("find C", "find C", "", ("C++",)), "")
        self.assertEqual(decide("find planet", "find plant", "", ("Planet",)), "")
        self.assertEqual(decide("find flour", "find flower", "", ("Flour",)), "")

    def test_duplicates_aliases_and_truncated_names_are_ambiguous(self):
        for labels, phrase in (
            (("Atlas", "ATLAS"), "show Atlas"),
            (("MapView", "Map View"), "find map view"),
            (("Queue", "The Queue"), "where is the queue"),
            (("Main Menu", "File Menu"), "show menu"),
            (("Atlas Pro",), "find Atlas"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(decide(phrase, phrase, phrase, labels), "")

    def test_unsafe_or_negated_readings_in_any_stream_veto(self):
        for rejected in (
            "do not show Atlas",
            "don't show Atlas",
            "show not Atlas",
            "find no Atlas",
            "click Atlas",
            "show or delete Atlas",
            "show Queue and then click Atlas actually Atlas",
            "maybe find Atlas",
            "show either Queue or Atlas",
            "please submit Atlas",
        ):
            for slot in range(3):
                transcripts = ["find Atlas"] * 3
                transcripts[slot] = rejected
                with self.subTest(slot=slot, rejected=rejected):
                    self.assertEqual(decide(*transcripts, self.labels), "")


class IndependentModelTests(unittest.TestCase):
    labels = ("Project Map", "Profiles", "Inbox", "Exports")

    def test_matching_explicit_requests_survive_bad_free_vosk(self):
        for free in ("", "weight is they are forwards", "the profiles", "or uh maybe"):
            self.assertEqual(
                corroborate(
                    "Where is ProjectMap?",
                    free,
                    "Where is project map.",
                    "",
                    self.labels,
                ),
                ("final", "Project Map"),
            )
        self.assertEqual(
            corroborate(
                "Find Inbox",
                "unrelated syllables",
                "Show me the Inbox",
                "Inbox",
                self.labels,
            ),
            ("final", "Inbox"),
        )

    def test_unverified_differently_worded_requests_and_verifier_conflict(self):
        self.assertEqual(
            corroborate("Find Inbox", "", "Show me the Inbox", "", self.labels),
            ("clear", ""),
        )
        self.assertEqual(
            corroborate("Find Inbox", "", "Find Inbox", "Profiles", self.labels),
            ("clear", ""),
        )

    def test_scene_label_only_requires_two_unrestricted_explicit_requests(self):
        for first, free, words, verified, kind in (
            ("the inbox", "where is inbox", "Show the inbox", "Inbox", "final"),
            ("inbox", "the inbox", "Show inbox", "Inbox", "clear"),
            ("inbox", "where is inbox", "the inbox", "Inbox", "clear"),
            ("inbox", "where is inbox", "Show inbox", "", "clear"),
            ("inbox", "where is profiles", "Show inbox", "Inbox", "clear"),
            ("inbox", "where is inbox", "Click inbox", "Inbox", "clear"),
            ("[unk] inbox", "where is inbox", "Show inbox", "Inbox", "clear"),
        ):
            with self.subTest(first=first, free=free, words=words, verified=verified):
                self.assertEqual(
                    corroborate(first, free, words, verified, self.labels),
                    (kind, "Inbox" if kind == "final" else ""),
                )

    def test_unrestricted_word_agreement_survives_a_missing_article(self):
        first = "could you find me project map"
        words = "Could you find me a project map?"
        for free, expected in (
            (words, ("final", "Project Map")),
            ("project map", ("clear", "")),
            ("could you find me an inbox", ("clear", "")),
            ("don't find me a project map", ("clear", "")),
        ):
            self.assertEqual(corroborate(first, free, words, "", self.labels), expected)

    def test_sorry_repairs_require_named_labels_and_keep_vetoes(self):
        for words, target in (
            ("Find inbox sorry profiles", "Profiles"),
            ("Find inbox sorry", ""),
            ("Find inbox sorry maybe profiles", ""),
            ("Find inbox sorry delete profiles", ""),
            ("Find the printer sorry profiles", ""),
        ):
            self.assertEqual(
                corroborate(words, words, words, "", self.labels),
                ("final", target) if target else ("clear", ""),
            )

    def test_suffix_alone_requires_review_even_with_verifier_label(self):
        for suffix in ("project map", "shower the ProjectMap", "we are project-map"):
            for verified in ("", "Project Map"):
                self.assertEqual(
                    corroborate(
                        "Locate the Project Map",
                        "incorrect sounds",
                        suffix,
                        verified,
                        self.labels,
                    ),
                    ("suggest", "Project Map"),
                )

    def test_substring_ambiguous_or_absent_target_never_suggested(self):
        for words in (
            "the imported files",
            "the enterpriseInbox",
            "both profiles and inbox",
            "profiles inbox",
            "the inbox actually",
            "find the private inbox",
            "the inbox files",
            "[unk] inbox",
            "",
        ):
            self.assertEqual(
                corroborate("Find Inbox", "", words, "", self.labels), ("clear", "")
            )
        self.assertEqual(
            corroborate("show inbox", "", "the inbox", "", ("Inbox", "INBOX")),
            ("clear", ""),
        )
        self.assertEqual(
            corroborate("Inbox", "", "find inbox", "Inbox", self.labels), ("clear", "")
        )
        self.assertEqual(
            corroborate(
                "Find Inbox",
                "",
                "openish Dropbox inbox",
                "",
                ("Dropbox Inbox", "Inbox"),
            ),
            ("clear", ""),
        )

    def test_free_vosk_clear_conflict_and_unsafe_input_veto(self):
        for free in (
            "please show Profiles",
            "do not show inbox",
            "click inbox",
            "send the inbox",
            "show profiles and inbox",
            "show profiles inbox",
            "actually delete it",
        ):
            self.assertEqual(
                corroborate(
                    "find the inbox", free, "Find the inbox", "Inbox", self.labels
                ),
                ("clear", ""),
            )
        for words in (
            "don't highlight inbox",
            "click the inbox",
            "run inbox",
            "never open inbox",
            "show profiles",
        ):
            self.assertEqual(
                corroborate("find inbox", "", words, "", self.labels), ("clear", "")
            )

    def test_explicit_corrections_resolve_last_target_only(self):
        first = "show the inbox actually the project map"
        words = "Where is Project Map?"
        self.assertEqual(
            corroborate(first, "garbled", words, "Project Map", self.labels),
            ("final", "Project Map"),
        )
        self.assertEqual(
            corroborate(first, "locate inbox", words, "Project Map", self.labels),
            ("clear", ""),
        )
        self.assertEqual(
            corroborate(first, "", "show the inbox", "Project Map", self.labels),
            ("clear", ""),
        )
        self.assertEqual(
            corroborate(first, "", "the inbox i mean project map", "", self.labels),
            ("clear", ""),
        )

    def test_matching_repairs_survive_unrecognized_intro_only(self):
        first = "show inbox actually project map"
        for reading, kind in (
            ("sure inbox actually project map", "final"),
            ("sure inbox and project map", "clear"),
            ("sure project map actually inbox", "clear"),
            ("sure inbox actually profiles", "clear"),
        ):
            self.assertEqual(
                corroborate(first, reading, first, "", self.labels)[0], kind
            )

    def test_companion_repair_homophone_requires_the_same_sequence(self):
        words = "where is inbox no i mean project map"
        self.assertEqual(
            corroborate(
                words, "where is inbox know i mean project map", words, "", self.labels
            ),
            ("final", "Project Map"),
        )
        self.assertEqual(
            corroborate(
                words,
                "where is profiles know i mean project map",
                words,
                "",
                self.labels,
            ),
            ("clear", ""),
        )
        self.assertEqual(
            corroborate(
                "where is inbox",
                "where is profiles know i mean inbox",
                "where is inbox",
                "",
                self.labels,
            ),
            ("clear", ""),
        )

    def test_locator_can_name_an_action_label(self):
        self.assertEqual(
            corroborate("show Open Tabs", "", "Show open tabs", "", ("Open Tabs",)),
            ("final", "Open Tabs"),
        )
        self.assertEqual(
            corroborate("open tabs", "", "open tabs", "Open Tabs", ("Open Tabs",)),
            ("clear", ""),
        )


if __name__ == "__main__":
    unittest.main()
