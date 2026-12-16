"""Small offline documents with stable IDs. No user paths or network sources."""

import hashlib
import re
import unicodedata

from .supervisor import Artifact

_CONTENT = {
    "Weather": "Clear mornings through Friday. Rain after 18:00 on Saturday.",
    "Garden": "Sow chives and thyme. Move the seedlings outdoors in May.",
    "Music": "Sound check at four. Doors open at six. Last set at ten.",
    "Travel": "Northbound platform 2. Meet by the clock at 09:15.",
    "Calendar": "Wednesday team review. Thursday walkthrough. Friday handoff.",
    "Library": "Returns due on Tuesday. The reading room opens at nine.",
}
FILES = {
    label.lower(): f"{label}\n\n{body}\n".encode() for label, body in _CONTENT.items()
}
CATALOG = tuple(
    Artifact(
        key, key.title(), f"{key}.txt", hashlib.sha256(data).hexdigest(), len(data)
    )
    for key, data in FILES.items()
)

_REQUEST = re.compile(
    r"^(?:please[, ]+)?(?:"
    r"(?:(?:can|could|would|will) you |i(?:['’]d like| would like| want| need) (?:you )?to )?"
    r"(?:please[, ]+)?(?:save|download)(?: me)?"
    r"|(?:would|do) you mind (?:saving|downloading)"
    r"|(?:can|could|may) i (?:please )?(?:have|get) a copy of"
    r"|i(?:['’]d| would) like a copy of"
    r") +"
)
_QUOTED = r'"[^"]+"|“[^”]+”|' r"(?<!\w)'[^']+'(?!\w)|‘[^’]+’"
_REPAIR = re.compile(
    rf"{_QUOTED}|(?P<repair>(?: *[,.;?!—–] *| +)"
    r"(?:(?:no[, ]+)?(?:actually(?: i meant?)?|i meant?|make that)"
    r"|(?:no[, ]+)?(?:sorry|wait)(?:[, ]+(?:i meant?|make that|actually))?"
    r"|on second thought|rather)"
    r"[, ]+)"
)
_ADJUNCT = re.compile(
    r"[, ]+(?:please(?:[, ]+for me)?|for me(?:[, ]+please)?|instead(?:[, ]+please)?)$"
)
_NAMED = re.compile(
    r"^(?:(?:a )?copy of )?(?:(?:the )?(?:file|report|document) (?:named|called|titled) )?"
)
_ARTICLE = re.compile(r"^(?:the|a|an) ")
_FILE_END = re.compile(r" (?:file|report|document)$")
_VETO = re.compile(
    r"\b(?:not|never|cannot|unless|without|cancel|no thanks|never mind|"
    r"forget (?:it|that)|leave (?:it|that)|scratch that|instead of)\b|n['’]t\b|^no\b"
)
_OTHER_ACTION = (
    r"(?:open|move|rename|delete|remove|overwrite|share|send|email|copy|upload|"
    r"print|extract|run|launch|click|press|execute|install|create|stop|skip)"
)
_ACTION = re.compile(
    rf"^(?:please[, ]+)?(?:(?:can|could|would|will) you (?:please[, ]+)?)?{_OTHER_ACTION}\b"
)
_ACTION_CHAIN = re.compile(
    rf"(?:\b(?:and|or|then|also|afterwards) +|[,;.] +)(?:please +)?"
    rf"(?:{_OTHER_ACTION}|save|download)\b"
)
_EXTRA = re.compile(r"[,;] +|[&+]|\b(?:and|or|plus|then|as|to|into|onto|in|under)\b")
_DESTINATION = frozenset({"as", "to", "into", "onto", "in", "under"})

_DOCUMENT_POLITE = re.compile(
    r"^(?:please[, ]+)?(?:(?P<mind>(?:would|do) you mind) |"
    r"(?:can|could|would|will) you (?:be able to )?|"
    r"i(?:['’]d like| would like| want) (?:you )?to )?(?:please[, ]+)?"
)
_DOCUMENT_ADJUNCT = re.compile(
    r",? (?:for me(?:,? please)?|please(?:,? for me)?|thanks)$"
)
_DOCUMENT_GERUNDS = {
    "turning": "turn",
    "converting": "convert",
    "making": "make",
    "creating": "create",
    "generating": "generate",
    "saving": "save",
}
_LAST_SAMPLE = (
    r"(?:it|(?:this|that)(?: (?:file|sample|one|download))?|"
    r"what (?:i|you|we) just saved|the (?:"
    r"(?:last(?: saved)?|most recently saved|just[-‐ ]saved) (?:file|sample|download)"
    r"(?: (?:i|you|we) saved)?|"
    r"(?:file|sample|download|one) (?:that )?(?:(?:i|you|we|was) )?just saved))"
)
_DOCUMENT_FORMAT = (
    r"(?:a )?(?:new )?(?:(?:microsoft )?word (?:document|doc|file)|"
    r"document|\.?docx(?: (?:document|file|version))?)"
)
_DOCUMENT_REQUEST = re.compile(
    rf"(?:(?:turn|convert|make) {_LAST_SAMPLE} (?:to|into) {_DOCUMENT_FORMAT}|"
    rf"make {_LAST_SAMPLE} {_DOCUMENT_FORMAT}|save {_LAST_SAMPLE} as {_DOCUMENT_FORMAT}|"
    rf"(?:(?:make|create|generate)(?: me)?|i(?:['’]d| would) like) {_DOCUMENT_FORMAT}"
    rf"(?: for me)? (?:from|using|out of|of) {_LAST_SAMPLE})"
)


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def document_request(text: str) -> bool:
    """Recognize a single DOCX follow-up referring to the current saved sample."""
    if type(text) is not str or len(text) > 256 or not text.isprintable():
        return False
    text = normalize(text).rstrip("?.!").strip()
    opening = _DOCUMENT_POLITE.match(text)
    request = _DOCUMENT_ADJUNCT.sub("", text[opening.end() :])
    if opening["mind"]:
        verb, separator, rest = request.partition(" ")
        if verb not in _DOCUMENT_GERUNDS:
            return False
        request = _DOCUMENT_GERUNDS[verb] + separator + rest
    return _DOCUMENT_REQUEST.fullmatch(request) is not None


def unique(name, rows):
    rows = tuple(rows)
    key = normalize(name)
    found = [row for row in rows if normalize(row.label) == key]
    if len(found) == 1 and sum(r.key == found[0].key for r in rows) == 1:
        return found[0]
    return None


def _subjects(text):
    # Keep literal interpretations alongside grammatical ones. For example,
    # "the Survey Report" could name either Survey Report or Survey.
    names = {text, text.rstrip("?.!").strip()}
    for qualifier in (_REQUEST, _ADJUNCT, _NAMED, _ARTICLE, _FILE_END):
        names.update(qualifier.sub("", name, count=1) for name in tuple(names))
    return {name[1:-1] if re.fullmatch(_QUOTED, name) else name for name in names} - {
        "",
        ".",
        "..",
    }


def _matches(text, rows):
    names = _subjects(text)
    return [
        row for row in rows if {normalize(row.label), normalize(row.filename)} & names
    ]


def _extra_task(text, rows):
    # A conjunction inside a title is ordinary unless it can also join two
    # actual file references. A destination following a file is always refused.
    for separator in _EXTRA.finditer(text):
        if _matches(text[: separator.start()].strip(), rows) and (
            separator.group() in _DESTINATION
            or _matches(text[separator.end() :].strip(), rows)
        ):
            return True
    return False


def resolve(text, rows):
    """Select one named document. Never infer a destination from the instruction."""
    if type(text) is not str or len(text) > 256 or not text.isprintable():
        return None
    text = normalize(text)
    if not text or any(char in text for char in "\\/:<>|*"):
        return None
    rows = tuple(rows)
    parts = []
    start = 0
    for marker in _REPAIR.finditer(text):
        if marker["repair"]:
            parts.append(text[start : marker.start()])
            start = marker.end()
    parts.append(text[start:])
    if len(parts) > 3:
        return None

    # A literal title that also reads as a correction is ambiguous.
    if len(parts) > 1 and _matches(text, rows):
        return None
    answer = None
    for part in parts:
        if (
            not part
            or document_request(part)
            or _VETO.search(part)
            or _ACTION.match(part)
            or _ACTION_CHAIN.search(_REQUEST.sub("", part, count=1))
            or _extra_task(part, rows)
        ):
            return None
        matches = _matches(part, rows)
        if len(matches) != 1 or unique(matches[0].label, rows) is not matches[0]:
            return None
        answer = matches[0]
    return answer
