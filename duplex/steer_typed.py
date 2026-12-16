"""Interpret a single typed request for the local drawing overlay."""

import re
import unicodedata

from .steer_consensus import _ARTICLE, _locator, _unsafe, _words

_ABSTAIN = ("abstain", "")
_NOTE = re.compile(r"(?:add|write) a note (?:that says|saying)\s+(.+)", re.IGNORECASE)
_POLITE = re.compile(r"^(?:(?:could|would|can) you\s+)?(?:please\s+)?", re.IGNORECASE)
_CLEAR = re.compile(
    r"(?:clear|(?:clear|erase) (?:the |my )?(?:drawing|annotations|overlay))[.!]?"
)
_NEGATION = re.compile(r"\b(?:no|not|never|cannot|without|stop|cancel)\b|n['’]t\b")
_ACTION = (
    r"(?:click|double[- ]click|right[- ]click|tap|press|open|launch|run|execute|"
    r"send|submit|upload|download|delete|move|drag|scroll|type|paste|install|purchase)"
)
_NEXT_ACTION = re.compile(
    rf"(?:\b(?:then|and|also|instead|please|to)\s+|[,;:.!?&]\s*){_ACTION}\b"
)
_NOTE_COMMAND = re.compile(rf"^(?:please\s+)?{_ACTION}\b")
_PRONOUNS = {"it", "that", "this", "that one", "this one", "the same one"}


def _key(text):
    return " ".join(
        unicodedata.normalize("NFKC", text).casefold().replace("’", "'").split()
    )


def _targets(subjects, labels, last, text):
    forms = {
        form for subject in subjects for form in (subject, _ARTICLE.sub("", subject))
    }
    if any(_NEXT_ACTION.search(subject) for subject in subjects):
        return []
    # A typed target must also be present literally. Punctuation or spacing
    # lost during spoken normalization cannot turn one name into another.
    indices = {
        i
        for i, label in enumerate(labels)
        if _words(label) in forms and _key(label) in text
    }
    if forms & _PRONOUNS:
        if not isinstance(last, str):
            return []
        previous = [i for i, label in enumerate(labels) if _key(label) == _key(last)]
        if len(previous) != 1:
            return []
        indices.update(previous)
    return [labels[i] for i in indices]


def typed(
    text: str, labels: tuple[str, ...], last: str | None = None
) -> tuple[str, str]:
    """Return one overlay operation. A pronoun needs an unambiguous current label."""
    if (
        type(text) is not str
        or not text.strip()
        or any(unicodedata.category(c).startswith("C") for c in text)
        or type(labels) is not tuple
        or any(type(label) is not str for label in labels)
    ):
        return _ABSTAIN
    request = _POLITE.sub("", text.strip(), count=1)
    key = _key(request)
    note = _NOTE.fullmatch(request)
    if note:
        payload = note[1].strip()
        for left, right in (('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’")):
            if (
                len(payload) >= 2
                and payload.startswith(left)
                and payload.endswith(right)
            ):
                payload = payload[1:-1].strip()
                break
        normalized = _key(payload)
        if (
            not payload
            or _NEGATION.search(normalized)
            or _NEXT_ACTION.search(normalized)
            or _NOTE_COMMAND.match(normalized)
        ):
            return _ABSTAIN
        return "note", payload
    if _CLEAR.fullmatch(key):
        return "clear", ""
    if len(text) > 2048:
        return _ABSTAIN
    names = [(_words(label).replace(" ", ""), label) for label in labels]
    if _unsafe(text, names):
        return _ABSTAIN
    label, head = _locator(text, lambda subjects: _targets(subjects, labels, last, key))
    if not head or not label:
        return _ABSTAIN
    kind = "circle" if re.search(r"\b(?:circle|circling)\b", head[0]) else "point"
    return kind, label
