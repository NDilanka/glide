"""Interpret a single typed request for the local drawing overlay."""

import re
import unicodedata

_ABSTAIN = ("abstain", "")
_POINT = (
    r"(?:show me where|show me|show|where is|where are|where's|"
    r"where can i find|find|locate|highlight|point to|point at)"
)
_CIRCLE = r"(?:draw a circle around|draw a circle on|circle)"
_REQUEST = re.compile(rf"(?:(?P<circle>{_CIRCLE})|{_POINT})\s+(?P<target>.+)")
_NOTE = re.compile(r"(?:add|write) a note (?:that says|saying)\s+(.+)", re.IGNORECASE)
_POLITE = re.compile(r"^(?:(?:could|would|can) you\s+)?(?:please\s+)?", re.IGNORECASE)
_CLEAR = re.compile(
    r"(?:clear|(?:clear|erase) (?:the |my )?(?:drawing|annotations|overlay))[.!]?"
)
_REPAIR = re.compile(r"\s*[,—–]?\s+\b(?:no[,]? i mean|i mean|actually)\b[, ]*")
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


def _resolve(target, labels, last):
    # Consider punctuation as either part of a literal label or sentence punctuation.
    readings = {target, target.removesuffix(" please"), target.rstrip(".?!")}
    readings.update(t.removesuffix(" please").rstrip(".?!") for t in tuple(readings))
    readings.update(re.sub(r"^(?:the|a|an) ", "", t) for t in tuple(readings))
    matches = [i for i, label in enumerate(labels) if _key(label) in readings]
    if readings & _PRONOUNS:
        if not isinstance(last, str):
            return None
        previous = [i for i, label in enumerate(labels) if _key(label) == _key(last)]
        if len(previous) != 1:
            return None
        matches = set(matches).union(previous)
    if len(matches) == 1:
        return labels[next(iter(matches))]
    return None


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
    segments = _REPAIR.split(key)
    kind = None
    selected = None
    for segment in segments:
        match = _REQUEST.fullmatch(segment)
        if match:
            kind = "circle" if match.group("circle") else "point"
            target = match.group("target")
            if segment.startswith("show me where "):
                target = re.sub(r" (?:is|are)([?.!]?)$", r"\1", target)
        elif kind and not _NOTE_COMMAND.match(segment):
            target = segment
        else:
            return _ABSTAIN
        if _NEGATION.search(target) or _NEXT_ACTION.search(target):
            return _ABSTAIN
        selected = _resolve(target, labels, last)
        if selected is None:
            return _ABSTAIN
    return (kind, selected) if kind and selected else _ABSTAIN
