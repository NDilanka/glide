"""Typed file guidance and one-reference follow-ups. No action dispatch here."""

import re

from duplex.steer_consensus import _REQUEST as _LOCATE
from duplex.steer_consensus import _locator, _words

from .catalog import _ADJUNCT, _REQUEST, _subjects, normalize, resolve, unique

_REFERENCE = re.compile(
    r"(?:(?:a )?copy of )?(?:it|that|this|(?:that|this) (?:one|file|document)|"
    r"(?:the |that |this )?(?:highlighted|selected|same|current|outlined) (?:one|file|document)|"
    r"(?:the|that) (?:one|file|document) (?:(?:that )?you (?:just )?"
    r"(?:highlighted|marked|showed me|pointed (?:to|out))(?: a moment ago)?|"
    r"(?:that(?:'s| is)|which is) (?:highlighted|marked|selected)))"
)
_OTHER = re.compile(
    r"\b(?:delete|move|open|run|execute|share|rename|remove|upload|email|send|"
    r"save|download|cancel|overwrite|click|press|discard)\b"
)
_ROW = re.compile(
    r"^(?:(?:could|can|would) you (?:please )?(?:tell|show) me )?"
    r"(?:which|what) (?:row|line) (?:is|has) (.+?)(?: (?:on|in))?[?.!]*$"
)
_QUALIFIER = re.compile(
    r"(?:, | +with +)(?:the |a )?"
    r"(?P<kind>markdown|plain text|text|\.md|\.txt) (?:version|file|extension)[.!?]*$"
)
_LOCATION = re.compile(r"\b(?:in|on) (?:this|the) (?:list|queue)(?= (?:is|are) |[?.!]*$)")
_SEE = re.compile(
    r"^i(?: would like|'d like| want| need) to see (?:the )?(?:row|entry|item) for "
)
_QUOTED = re.compile(r'"([^"]+)"|“([^”]+)”|‘([^’]+)’|(?<!\w)\'([^\']+)\'(?!\w)')


def _quoted_target(text, rows):
    """Quoted words can name a file but cannot act as a second instruction."""
    quoted = list(_QUOTED.finditer(text))
    if len(quoted) != 1:
        return None
    literal = quoted[0]
    name = next(v for v in literal.groups() if v is not None)
    choices = [row for row in rows if name in (normalize(row.label), normalize(row.filename))]
    if len(choices) != 1 or unique(choices[0].label, rows) is None:
        return None
    # Match just the surrounding language, including the user's negation.
    token = "quotedfilename"
    if token in text:
        return None
    outer = text[:literal.start()] + token + text[literal.end():]
    if _OTHER.search(outer):
        return None
    def matches(subjects):
        return [token] if any(token in _subjects(subject) for subject in subjects) else []
    label, verb = _locator(outer, matches)
    return choices[0] if verb and label == token else None


def _highlight(text, rows):
    """Match an entire location request against names and filenames."""
    if _QUOTED.search(text):
        return _quoted_target(text, rows)
    if _OTHER.search(text):
        return None
    labels = {_words(alias) for row in rows for alias in (row.label, row.filename)}

    def matches(subjects):
        candidates = {
            word
            for phrase in subjects
            for word in _subjects(phrase)
            if word in labels
        }
        return [
            row.label
            for row in rows
            if any(
                _words(alias) in candidates and normalize(alias) in text
                for alias in (row.label, row.filename)
            )
        ]

    label, verb = _locator(text, matches)
    if not label or not verb or resolve(text, rows):
        return None
    return unique(label, rows)


def _guidance_subject(text, rows):
    """Interpret list-specific descriptions only for a location request."""
    original = text
    qualifier = _QUALIFIER.search(text)
    if qualifier:
        text = text[:qualifier.start()]
    text = _LOCATION.sub("", text).replace("  ", " ")
    text = _SEE.sub("show me ", text)
    text = re.sub(r"^(?:would|do) you mind showing me where ", "show me where ", text)
    text = re.sub(r"\b(?:row|entry) (?=marked |named |called |labelled |labeled )", "item ", text)
    location = _ROW.fullmatch(text)
    if location:
        text = "where is " + location[1]
    if not _LOCATE.match(_words(text)):
        return None, False
    # Do not discard a literal interpretation of the whole displayed name.
    row = _highlight(text, rows)
    if text != original:
        literal = _highlight(original, rows)
        if literal and literal != row:
            return None, True
    if row and qualifier:
        extension = ".md" if qualifier["kind"] in (".md", "markdown") else ".txt"
        if not row.filename.casefold().endswith(extension):
            return None, True
    return row, True


def interpret(text, rows, reference=None):
    """Return a highlight, a request for review, or a refusal.

    A reference is the original immutable artifact, never its ordinal. The
    caller must additionally verify the row and source are still current.
    """
    if type(text) is not str or not text.isprintable() or len(text) > 256:
        return "none", None
    text = normalize(text).replace("’", "'")
    rows = tuple(rows)
    if not text or not rows or any(ch in text for ch in "\\/:<>|*"):
        return "none", None
    cleaned = _ADJUNCT.sub("", text.rstrip("?.!").strip()).removeprefix("go ahead and ")
    command = _REQUEST.match(cleaned)
    if command and _REFERENCE.fullmatch(cleaned[command.end() :]):
        # A file named "It" or "That one" is also a possible reading.
        if (
            reference is not None
            and unique(reference.label, rows) == reference
            and not any(resolve(cleaned, [row]) for row in rows)
        ):
            return "review", reference
        return "none", None
    row, asked = _guidance_subject(text, rows)
    if asked:
        return ("highlight", row) if row is not None else ("none", None)
    row = resolve(text, rows)
    return ("review", row) if row is not None else ("none", None)
