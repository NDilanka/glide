"""Combine request forms, corrections and exclusions on an independent label set."""

import unittest
from itertools import product

from .steer_consensus import corroborate
from .steer_typed import typed


def cases():
    def check(text, labels, target="", kind="point"):
        return text, tuple(labels), target, kind

    prefixes = (
        "Would you please ",
        "Any chance you could ",
        "I'd appreciate it if you would ",
        "Will you do me a favour and ",
    )
    verbs = (
        ("point me towards", "point"),
        ("highlight", "point"),
        ("draw a circle on", "circle"),
    )
    labels = ("Copper Ledger", "North Orchard", "Harbor Notes")
    for pre, (verb, kind), label, tail in product(
        prefixes,
        verbs,
        labels,
        ("", " tile when you can", " on this page", " for me please"),
    ):
        q = f"{pre}{verb} {label}{tail}"
        yield check(q, labels, label, kind)
        for before, after in (
            ("Someone asked ", ""),
            ("", " then send it"),
            ("", " or the other one"),
            ("", " actually never mind"),
            ('My notes say "', '"'),
            ("", " if the other one is unavailable"),
        ):
            yield check(before + q + after, labels)
        yield check(q.replace(verb, "do not " + verb), labels)
        yield check(q, labels + (label,))
        if tail:
            yield check(q, labels + (label + tail,))

    for cue, label, verb in product(
        ("oops I meant", "on second thought", "sorry I meant to ask for"),
        labels[:2],
        ("find", "circle"),
    ):
        q = f"{verb} Harbor Notes {cue} {label}"
        yield check(q, labels, label, verb if verb == "circle" else "point")
        for bad in (
            "missing entry",
            "Harbor Notes and Copper Ledger",
            "click Harbor Notes",
            "private Harbor Notes",
        ):
            yield check(q.replace("Harbor Notes", bad), labels)
        yield check(q, labels + (f"Harbor Notes {cue} {label}",))
    for label in labels:
        for frame in (
            "I want to know where {} is in this window",
            "Where could I see {} on here",
            "Could you show which one reads {}",
            "Locate whichever is labelled {}",
        ):
            yield check(frame.format(label), labels, label)
            yield check("She said " + frame.format(label), labels)
            yield check(frame.format("either " + label), labels)
            yield check(frame.format(label), labels + (label,))


class CompositionTests(unittest.TestCase):
    def test_requests_and_exclusions(self):
        requests = controls = 0
        for text, labels, target, kind in cases():
            with self.subTest(text=text, labels=labels):
                self.assertEqual(
                    typed(text, labels), (kind, target) if target else ("abstain", "")
                )
                self.assertEqual(
                    corroborate(text, text, text, "", labels),
                    ("final", target) if target else ("clear", ""),
                )
            if target:
                requests += 1
            else:
                controls += 1
        self.assertEqual((requests, controls), (168, 1356))
