"""Read a requested new document's two quoted fields without inferring edits."""

import re

QUOTED = re.compile(
    r'"([^"\r\n]+)"|“([^”\r\n]+)”|'
    r"‘((?:[^’\r\n]|(?<=\w)’(?=\w))+)’(?!\w)|"
    r"(?<!\w)'((?:[^'\r\n]|(?<=\w)'(?=\w))+)'(?!\w)"
)
# Each marker replaces one actual literal. User text cannot supply a marker.
_FIELD = "\x00"
_POLITE = r"(?:(?:please|first|also|(?:could|can|would) you) )*"
_DOC = r"(?:a )?(?:(?:new|fresh) )?(?:word )?(?:document|doc|memo)"
_CREATE = rf"(?:start|create|make|write|draft|prepare) (?:me )?{_DOC}"
_TITLE = r"(?:titled|entitled|named|with (?:the |a )?(?:heading|title))"
_LINE = r"(?:the |a |its )?(?:(?:one|single|only) )?(?:body line|line of body text|body text|body|text)"
_BODY = (
    rf"(?:,? (?:and )?(?:containing|saying|that reads|with {_LINE}|body(?: text)?)[:,]? {_FIELD}"
    rf"|[.!?] (?:its |the )?(?:(?:only|single|one) )?(?:line of body text|body line|body text|body) "
    rf"(?:should be|is|reads) {_FIELD}"
    rf"|,? and (?:put|write|place) (?:exactly )?{_FIELD} (?:in|as) (?:the |its )?(?:body|body text))"
)
# An optional purpose labels the new document. Conjunctions, prepositions and
# direction words cannot turn that short noun phrase into a second instruction.
_PURPOSE_WORD = r"(?!(?:and|or|but|then|to|with|in|on|at|from|as|without|before|after|instead|please|not|don't|also|who|that|which|you|must|should|send|email|print|delete|save|upload|share|edit|rename)\b)[a-z]+"
_PURPOSE = rf"(?: for (?:the|our|my|a) {_PURPOSE_WORD}(?: {_PURPOSE_WORD}){{0,2}})?"
_INTRO = (
    rf"(?:{_CREATE}|i (?:need|want) {_DOC}|put this (?:in|into) {_DOC}){_PURPOSE}[.!?] "
)
_PATTERNS = tuple(
    re.compile(_POLITE + phrase + r"[.!?]?", re.IGNORECASE)
    for phrase in (
        rf"{_CREATE} {_TITLE} {_FIELD}{_BODY}",
        rf"{_INTRO}(?:call|name|title) it {_FIELD}{_BODY}",
        (
            rf"{_INTRO}use {_FIELD} (?:for|as) (?:the |its )?(?:title|heading) and {_FIELD} "
            r"(?:as|for) (?:the |its )?(?:(?:single|only|one) )?(?:line (?:below|under) it|body line|body text|body)"
        ),
    )
)


def extract_heading(request: str) -> tuple[str, str] | None:
    if not isinstance(request, str) or _FIELD in request:
        return None
    literals = list(QUOTED.finditer(request))
    if len(literals) != 2:
        return None
    title, body = (
        next(value for value in match.groups() if value is not None)
        for match in literals
    )
    if any(
        not text.strip() or not text.isprintable() or len(text) > limit
        for text, limit in ((title, 160), (body, 480))
    ):
        return None
    skeleton = " ".join(QUOTED.sub(_FIELD, request).split())
    return (
        (title, body)
        if any(pattern.fullmatch(skeleton) for pattern in _PATTERNS)
        else None
    )
