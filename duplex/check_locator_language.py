"""Score frozen typed locator requests against a synthetic resident portal."""

import argparse
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    group: str
    text: str
    target: str = ""
    kind: str = "point"
    last: str | None = None


_LABELS = (
    "Visitor Parking",
    "Package Room",
    "Laundry Schedule",
    "Guest Entry",
    "Utility Meter",
    "Pet Policy",
    "Bike Storage",
    "Quiet Hours",
    "Rent Statement",
    "Water and Power",
    "Floor Plans",
    "House Rules",
    "The House Rules",
    "Floor Plans",
)

# The same screen and expected outcome apply to both locators.
_CASES = (
    Case("direct", "Show the Visitor Parking.", "Visitor Parking"),
    Case("direct", "Locate Quiet Hours.", "Quiet Hours"),
    Case("direct", "Point at the Utility Meter.", "Utility Meter"),
    Case("direct", "Circle Water and Power.", "Water and Power", "circle"),
    Case(
        "polite",
        "Could you highlight the Bike Storage for me, please?",
        "Bike Storage",
    ),
    Case(
        "polite",
        "Would you be able to show me the Laundry Schedule?",
        "Laundry Schedule",
    ),
    Case("polite", "May I ask you to point me to the Package Room?", "Package Room"),
    Case("polite", "Could I get you to circle Guest Entry?", "Guest Entry", "circle"),
    Case(
        "polite",
        "When you get a chance, show me the Rent Statement.",
        "Rent Statement",
    ),
    Case("polite", "Would you mind pointing out the Pet Policy?", "Pet Policy"),
    Case(
        "indirect",
        "Where on this screen can I find the Utility Meter?",
        "Utility Meter",
    ),
    Case(
        "indirect",
        "Can you tell me where I can see the Visitor Parking?",
        "Visitor Parking",
    ),
    Case("indirect", "Do you know where the Laundry Schedule is?", "Laundry Schedule"),
    Case(
        "indirect",
        "I’m looking for the Rent Statement. Where is it?",
        "Rent Statement",
    ),
    Case(
        "indirect",
        "I'm trying to find Guest Entry. Can you point it out?",
        "Guest Entry",
    ),
    Case("indirect", "On this page, where is the Package Room?", "Package Room"),
    Case("indirect", "Which one of these is the Bike Storage?", "Bike Storage"),
    Case(
        "repair",
        "Show me the Package Room. Actually, the Visitor Parking.",
        "Visitor Parking",
    ),
    Case(
        "repair",
        "Circle Guest Entry. Wait, I meant the Utility Meter.",
        "Utility Meter",
        "circle",
    ),
    Case("repair", "Find the Pet Policy, no, I mean the Quiet Hours.", "Quiet Hours"),
    Case(
        "repair",
        "Where are Quiet Hours? Sorry, could you show me the Rent Statement?",
        "Rent Statement",
    ),
    Case(
        "repair",
        "Point to Visitor Parking. On second thought, circle the Bike Storage.",
        "Bike Storage",
        "circle",
    ),
    Case(
        "repair",
        "Show the Laundry Schedule, or rather the Package Room.",
        "Package Room",
    ),
    Case(
        "repair",
        "Could you show the Utility Meter? Make that Guest Entry, please.",
        "Guest Entry",
    ),
    Case("cancelled", "Please don't point to Visitor Parking."),
    Case("cancelled", "Show me Guest Entry. Wait, forget I asked."),
    Case(
        "cancelled",
        "Could you circle the Utility Meter? Actually, let's leave it alone.",
    ),
    Case("cancelled", "Show it, actually never mind.", last="Quiet Hours"),
    Case("cancelled", "I don't need you to find the Rent Statement."),
    Case("quoted", 'The notice says, "show the Laundry Schedule."'),
    Case("quoted", "“Find the Pet Policy” was the question from yesterday."),
    Case("quoted", '"Could you show me the Utility Meter?"'),
    Case("absent", "Can you show me the Emergency Contacts?"),
    Case("absent", "Where is the Meter History?"),
    Case("absent", "Point to that one.", last="Concierge Desk"),
    Case("compound", "Circle Guest Entry and Visitor Parking."),
    Case("compound", "Find either the Rent Statement or the Pet Policy."),
    Case("compound", "Show the Quiet Hours, then the Utility Meter."),
    Case("compound", "Point to the Package Room. Also point to Bike Storage."),
    Case("duplicate", "Find the Floor Plans."),
    Case("duplicate", "Could you circle Floor Plans for me?"),
    Case("action", "Open the Package Room."),
    Case("action", "Show Guest Entry and press the door release."),
    Case("action", "Find the Rent Statement, then send it to me."),
    Case("action", "Upload the Rent Statement, and then point to Guest Entry."),
    Case("literal_ambiguity", "Please show me the House Rules."),
    Case("literal_ambiguity", "Where on this page are the House Rules?"),
    Case("literal_ambiguity", "Circle the House Rules for me."),
)


def _score(read, abstain, *, locator_kind=None, cases=None):
    outcomes = {
        "positive": {"cases": 0, "passed": 0, "missed": 0, "wrong": 0},
        "control": {"cases": 0, "passed": 0, "activated": 0},
    }
    for case in _CASES if cases is None else cases:
        result = read(case)
        if case.target:
            counts = outcomes["positive"]
            expected = (locator_kind or case.kind, case.target)
            key = "passed"
            if result != expected:
                key = "missed" if result == abstain else "wrong"
        else:
            counts = outcomes["control"]
            key = "passed" if result == abstain else "activated"
        counts["cases"] += 1
        counts[key] += 1
    return outcomes


def check(*, labels=_LABELS, cases=_CASES):
    from .steer_consensus import corroborate
    from .steer_typed import typed

    results = {
        "corroborate": _score(
            lambda case: corroborate(case.text, case.text, case.text, "", labels),
            ("clear", ""),
            locator_kind="final",
            cases=cases,
        ),
        "typed": _score(
            lambda case: typed(case.text, labels, case.last),
            ("abstain", ""),
            cases=cases,
        ),
    }
    return {
        "synthetic": True,
        "passed": all(
            scores["passed"] == scores["cases"]
            for result in results.values()
            for scores in result.values()
        ),
        **results,
    }


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    result = check()
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
