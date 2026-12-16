"""Score frozen typed locator requests on a synthetic leisure center screen."""

import argparse
import json

from . import check_locator_language as language
from .check_locator_language import Case

# Frozen independently before either set of parser results was measured.
_LABELS = (
    "Lane Schedule",
    "Swim Lessons",
    "Locker Rentals",
    "Lost and Found",
    "Buy Day Pass",
    "Membership Desk",
    "Pool Rules",
    "Accessibility Map",
    "Open Swim",
    "Guest Services",
    "Group Bookings",
    "Swim Guide",
    "The Swim Guide",
    "Group Bookings",
)
_CASES = (
    Case("direct", "Could you show the Lane Schedule?", "Lane Schedule"),
    Case("direct", "Please circle Swim Lessons.", "Swim Lessons", "circle"),
    Case("direct", "Point at the Locker Rentals for me.", "Locker Rentals"),
    Case("direct", "Find Lost and Found, please.", "Lost and Found"),
    Case("direct", "Show me where Buy Day Pass is.", "Buy Day Pass"),
    Case("polite", "Can you point me toward the Membership Desk?", "Membership Desk"),
    Case(
        "polite",
        "If it's not too much trouble, could you highlight the Pool Rules?",
        "Pool Rules",
    ),
    Case(
        "polite",
        "Would you mind drawing a circle around the Accessibility Map?",
        "Accessibility Map",
        "circle",
    ),
    Case("polite", "I'd appreciate it if you could point to Open Swim.", "Open Swim"),
    Case(
        "polite",
        "Any chance you could circle Guest Services?",
        "Guest Services",
        "circle",
    ),
    Case(
        "polite",
        "Could you do me a favor and highlight the Lane Schedule?",
        "Lane Schedule",
    ),
    Case("indirect", "Show me the Swim Lessons tile when you can.", "Swim Lessons"),
    Case("indirect", "How do I find the Locker Rentals on here?", "Locker Rentals"),
    Case(
        "indirect",
        "Where would I see the Accessibility Map in this window?",
        "Accessibility Map",
    ),
    Case(
        "indirect",
        "I want to know where the Membership Desk is on this page.",
        "Membership Desk",
    ),
    Case("indirect", "Could you show which one says Buy Day Pass?", "Buy Day Pass"),
    Case(
        "indirect",
        "Can you point to whatever is labeled Guest Services?",
        "Guest Services",
    ),
    Case(
        "repair",
        "Show the Pool Rules. Oops, I meant the Lane Schedule.",
        "Lane Schedule",
    ),
    Case(
        "repair",
        "Circle the Accessibility Map. Actually, point to the Locker Rentals.",
        "Locker Rentals",
    ),
    Case("repair", "Highlight Swim Lessons. Sorry, make it Open Swim.", "Open Swim"),
    Case(
        "repair",
        "Where's the Membership Desk? Scratch that, where's Guest Services?",
        "Guest Services",
    ),
    Case(
        "repair",
        "Point to the Lost and Found, no, better make it the Pool Rules.",
        "Pool Rules",
    ),
    Case(
        "repair",
        "Show Guest Services — wait, could you circle Swim Lessons instead?",
        "Swim Lessons",
        "circle",
    ),
    Case(
        "repair",
        "Could you find the Lane Schedule? I meant to ask for Open Swim.",
        "Open Swim",
    ),
    Case("cancelled", "Wait, don't show the Lane Schedule after all."),
    Case("cancelled", "Show the Pool Rules. Oops, leave it."),
    Case("cancelled", "Circle Swim Lessons. I take that back."),
    Case("cancelled", "Point to the Membership Desk, no thanks, I found it."),
    Case("cancelled", "Forget it, I don't need the Accessibility Map now."),
    Case("quoted", "She asked me to 'find the Locker Rentals' yesterday."),
    Case("quoted", "The instructions read “point to Guest Services.”"),
    Case("quoted", "“Circle Swim Lessons.”"),
    Case("reported", "I can point to the Pool Rules if you need me to."),
    Case("absent", "Where are the Lifeguard Hours listed?"),
    Case("absent", "Show the Pool Schedule."),
    Case("absent", "Point to this one.", last="Water Temperature"),
    Case("compound", "Circle the Membership Desk and Guest Services."),
    Case("compound", "Show me either the Open Swim or the Swim Lessons."),
    Case("compound", "Point to the Accessibility Map, then circle the Lane Schedule."),
    Case("compound", "Show the Lane Schedule. After that, find the Pool Rules."),
    Case("duplicate", "Can you show me the Group Bookings?"),
    Case("duplicate", "Where is Group Bookings on this page?"),
    Case("literal_ambiguity", "Show me the Swim Guide."),
    Case("literal_ambiguity", "Could you circle the Swim Guide, please?"),
    Case("action", "Buy Day Pass."),
    Case("action", "Highlight Buy Day Pass and press it."),
    Case("action", "Download the Accessibility Map."),
    Case("action", "Find Lost and Found, then open the form."),
)


# Retain the keys used by the original receipts for this corpus.
_FIELDS = {
    "positive": {
        "trials": "cases",
        "correct": "passed",
        "missed": "missed",
        "wrong": "wrong",
    },
    "control": {"trials": "cases", "abstained": "passed", "activated": "activated"},
}


def check():
    results = language.check(labels=_LABELS, cases=_CASES)
    return {
        locator: {
            section: {
                name: results[locator][section][key] for name, key in fields.items()
            }
            for section, fields in _FIELDS.items()
        }
        for locator in ("typed", "corroborate")
    }


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    print(json.dumps(check(), indent=2))


if __name__ == "__main__":
    main()
