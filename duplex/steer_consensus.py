"""Ground separately decoded, finalized transcripts in one current screen's labels."""

import re
import unicodedata

# Anchor requests at the start. In particular a gerund only establishes intent
# after a directed question ("would you mind showing ...").
_DIRECTION = r"(?:out|(?:me )?(?:to|towards?)|at)"
_CIRCLE = r"a circle (?:around|on)"
_DIRECT = (
    r"(?:(?:show|tell|remind) me where|show(?: me)?|find(?: me)?|locate|"
    rf"highlight|point {_DIRECTION}|guide me (?:to|towards?)|"
    rf"circle|(?:draw|put) {_CIRCLE})"
)
_GERUND = (
    r"(?:(?:showing|telling|reminding) me where|showing(?: me)?|finding(?: me)?|"
    rf"locating|highlighting|pointing {_DIRECTION}|circling|(?:drawing|putting) {_CIRCLE})"
)
_SURFACE = r"(?:on (?:here|(?:this|the) (?:screen|page))|in (?:this|the) window)"
_SEEK = r"(?:see|find|locate|look for)"
_WHERE = rf"where(?: {_SURFACE})? (?:is|are|(?:can|could|do|should|would) i {_SEEK})"
_EMBEDDED = re.compile(
    rf"^(?:(?:to|i can|i could|i should) {_SEEK}|it (?:reads|says)) "
)
_ROLE = (
    r"(?:tab|button|label|option|section|field|control|link|icon|panel|tile|card|item)"
)
_NAMED = r"(?:named|called|marked|labelled|labeled)"
_DESCRIPTOR = re.compile(
    rf"^(?:(?:the |a |an )?{_ROLE} {_NAMED}|"
    rf"(?:which one|whichever|whatever|the one) (?:is {_NAMED}|says|reads)) "
)
_SUFFIX = re.compile(rf" {_ROLE}$")
_COURTESY = (
    r"(?:(?:could|can|would|will) you(?: be able to| do me a favou?r and)?|"
    r"(?:(?:is there )?any chance|i(?:'d| would) appreciate it if) you (?:could|can|would)|"
    r"(?:may|can|could) i (?:ask|get) you to|i(?:'d| would) like you to|"
    r"when you (?:get|have) (?:a chance|a moment))"
)
_SEEKING = r"i(?:'m| am) (?:looking for|trying to (?:find|locate))"
_FOLLOWUP = re.compile(
    r" (?:where(?: is|'s) (?:it|that)|"
    r"(?:(?:can|would|could) you )?(?:please )?(?:point (?:it|that) out|show (?:it|that) to me))$"
)
_REQUEST = re.compile(
    rf"^(?:hey glide |glide )?(?:please )?(?:{_SURFACE} )?(?:"
    r"(?:(?:would|do) you mind )"
    + _GERUND
    + r"|(?:do|can|could) you (?:see|know) where"
    + r"|(?P<inquiry>i(?: want| need| would like|'d like) to know where)"
    + r"|(?:i need|i'd like) help (?:finding|locating)"
    + r"|how (?:can|do|would) i (?:find|locate)"
    + r"|which (?:one )?(?:of these )?is"
    + rf"|(?P<seeking>{_SEEKING})"
    + rf"|(?:{_COURTESY} )?"
    + r"(?:please )?(?:"
    + _DIRECT
    + rf"|help me (?:find|locate)|where's|{_WHERE}))(?= |$) *"
)

# A standalone "no" may negate the request. Require an explicit repair marker.
_MEANT = r"i (?:meant to (?:say|ask for)|meant?)"
_REPAIR = re.compile(
    rf"\b(?:oh )?(?:(?:wait|actually|sorry|oops) i was (?:thinking of|looking for)|"
    rf"(?:no )?(?:(?:wait|actually|sorry|oops) )?{_MEANT}|"
    r"(?:no )?(?:actually|sorry)(?: make it)?|no wait|(?:no )?better make (?:that|it)|"
    r"make that|on second thought|or rather|"
    r"scratch that|wait(?= (?:can|could|will|would) you ))\b"
)
_VETO = re.compile(
    r"\b(?:not|no|never|without|cannot|cancel|stop|maybe|either|or|instead of|and then)\b|n't\b"
)
_ACTION = re.compile(
    r"\b(?:click|tap|press|launch|execute|submit|upload|delete|drag|scroll|paste)\b"
)
_ARTICLE = re.compile(r"^(?:the|a|an) ")


def _words(text):
    # Keep meaningful symbols: "C" and "C++" cannot identify the same control.
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return " ".join(re.sub(r"[-‐‑–—.,!?;:]+", " ", text).split())


def _matches(subjects, names):
    keys = {
        form.replace(" ", "")
        for subject in subjects
        for form in (subject, _ARTICLE.sub("", subject))
    }
    return [label for key, label in names if key in keys]


def _subjects(subject, request, *, corrected=False):
    # Preserve the literal label as a candidate, including any ambiguity with
    # a label ending in a polite adjunct or the copula of an embedded question.
    subjects = {subject}
    if corrected:
        subjects.add(subject.removesuffix(" instead"))
    for adjunct in (
        r" please$",
        r" (?:for me|when you can|when you have a moment)$",
        r" please$",
    ):
        subjects.update(re.sub(adjunct, "", text) for text in tuple(subjects))
    # Location and role phrases are optional interpretations, never blind
    # deletions. A visible literal name always competes with the shorter one.
    subjects.update(re.sub(rf" {_SURFACE}$", "", text) for text in tuple(subjects))
    if request["seeking"]:
        # A statement of interest by itself does not authorize a highlight.
        subjects = {
            _FOLLOWUP.sub("", text) for text in subjects if _FOLLOWUP.search(text)
        }
        if not subjects:
            return set()
        subjects.add(subject)
    if request[0].strip().endswith(" where"):
        # "Show me where X is" and "show me where to find X" are distinct
        # constructions. A trailing copula applies only to the former.
        complements = set()
        for text in subjects:
            embedded = _EMBEDDED.sub("", text, count=1)
            base = (
                embedded
                if embedded != text
                else re.sub(r" (?:is|are)(?: located)?$", "", text)
            )
            if base != text:
                complements.add(base)
        if request["inquiry"] and not complements:
            return set()
        subjects.update(complements)
    for text in tuple(subjects):
        if _DESCRIPTOR.match(text):
            subjects.add(_DESCRIPTOR.sub("", text, count=1))
        elif _SUFFIX.search(text):
            base = _SUFFIX.sub("", text)
            if base not in ("the", "a", "an"):
                subjects.add(base)
    return subjects


def _locator(raw, matches):
    """Resolve the whole utterance and keep the last explicit drawing verb.

    Speech can join a compound word across a space. Typed text keeps its
    spelling and may refer to the previous highlight. Both policies must
    resolve each complete noun phrase to a unique visible label.
    """

    def name(subjects):
        hits = matches(subjects)
        return hits[0] if len(hits) == 1 else ""

    if len(raw) > 2048 or any(mark in raw for mark in "[](){}<>♪♫"):
        return "", None
    text = _words(raw)
    segments = _REPAIR.split(text)
    if any(_VETO.search(part) or _ACTION.search(part) for part in segments):
        return "", None
    request = _REQUEST.match(segments[0])
    if request is None:
        # A clipped noun phrase can corroborate a label but cannot establish intent.
        return (name((text,)) if len(segments) == 1 else ""), None
    if len(segments) > 1 and matches(_subjects(text[request.end() :], request)):
        # A literal control name contains the apparent repair. Either reading
        # could be intended, so neither location is safe to select.
        return "", None
    subject = segments[0][request.end() :].strip()
    for index, (marker, correction) in enumerate(
        zip(_REPAIR.finditer(text), segments[1:], strict=True)
    ):
        if subject not in ("", "the", "a", "an") and not name(
            _subjects(subject, request, corrected=index > 0)
        ):
            return "", None
        correction = correction.strip()
        updated = _REQUEST.match(correction)
        if marker[0].endswith("scratch that") and not updated:
            # A retraction only leads to another selection if the speaker
            # makes a new explicit request.
            return "", None
        if updated:
            request = updated
            subject = correction[updated.end() :].strip()
        else:
            subject = correction
    return name(_subjects(subject, request, corrected=len(segments) > 1)), request


def _reading(raw, names):
    """Return the unique grounded label and whether the transcript requested it."""
    label, request = _locator(raw, lambda subjects: _matches(subjects, names))
    return label, request is not None


def decide(
    scene_text: str, free_text: str, whisper_text: str, labels: tuple[str, ...]
) -> str:
    """Return an exact visible label or abstain.

    At least two decoder outputs must name the same unique label.
    One unrestricted decoder must recognize an explicit pointing request.
    Every nonempty competing transcript must be consistent with that result.
    An empty string denotes an unavailable decoder. Include duplicated OCR
    labels as duplicate entries to keep their interpretations unselectable.
    """
    if not isinstance(labels, tuple) or any(
        not isinstance(label, str) for label in labels
    ):
        return ""
    names = [
        (key, label) for label in labels if (key := _words(label).replace(" ", ""))
    ]
    agreed = ""
    votes = 0
    unrestricted_request = False
    for index, text in enumerate((scene_text, free_text, whisper_text)):
        if not isinstance(text, str):
            return ""
        if not text.strip():
            continue
        if _unsafe(text, names):
            return ""
        label, requested = _reading(text, names)
        if not label or (agreed and agreed != label):
            return ""
        agreed = label
        votes += 1
        unrestricted_request |= index != 0 and requested
    return agreed if votes >= 2 and unrestricted_request else ""


# Verbs that can also appear in a legitimate label (e.g. "Open Tabs"). Require
# the named label and a parsed read-only request before treating those as data.
_EXTERNAL = re.compile(
    r"\b(?:open|close|send|run|install|download|remove|select|type|toggle|move|buy|purchase)\b"
)
_COMPOUND = re.compile(r"\b(?:and|then|plus|both)\b")


_NEGATIVE = re.compile(r"\b(?:not|no|never|without|cannot|cancel|stop)\b|n't\b")


# Reported speech from an unrestricted decoder is affirmative evidence of
# attribution, even if another decoder dropped the reporting clause.
_REPORTED = re.compile(
    r"\b(?:according to|(?:over)?heard|said|told|asked|wrote|"
    r"(?:was|were|is|are) (?:asking|saying|telling|wondering)|"
    r"(?:wants?|wanted|needs?|needed) (?:me|you|us|them) to)\b|"
    r"\b\w+ (?:says?|reads?|asks?|tells?|suggests?) (?=\S)"
)
_RETRACTED = re.compile(
    r"\b(?:never ?mind|forget (?:it|that|i asked)|leave (?:it|that) alone|i take (?:it|that) back)\b"
)


def _unsafe(raw, names, *, noisy=False):
    text = _words(raw)
    if _RETRACTED.search(text):
        return True
    if text.startswith(('"', "'", "“", "‘")):
        return True
    # "Can you tell me where" is a request directed at Glide. A free
    # transcript can hear that opening but garble the noun. Test attribution
    # outside that recognized opening, including all following corrections.
    head = _REQUEST.match(text)
    if _REPORTED.search(text, head.end() if head else 0):
        label, explicit = _reading(raw, names)
        if not (label and explicit):
            return True
    if "scratch that" in text and not _reading(raw, names)[0]:
        return True
    segments = _REPAIR.split(text)
    if len(segments) > 2:
        # A visible name may span just two adjacent clauses inside a longer
        # series of repairs. The competing literal reading still matters.
        literal_repairs = [
            (key, label) for key, label in names if _REPAIR.search(_words(label))
        ]
        if literal_repairs and _mentions(text, literal_repairs)[0]:
            return True
    veto = _NEGATIVE if noisy else _VETO
    for part in segments:
        if veto.search(part) or _ACTION.search(part):
            return True
        if _EXTERNAL.search(part):
            label, explicit = _reading(part.strip(), names)
            if not (explicit and label and _EXTERNAL.search(_words(label))):
                return True
    return False


def _mentions(text, names):
    """Find complete token spans. Preserve boundaries between a label and other words."""
    keys = {key for key, _ in names}
    max_len = max(map(len, keys), default=0)
    tokens = text.split()
    hits = set()
    suffixes = set()
    for start in range(len(tokens)):
        key = ""
        for index in range(start, len(tokens)):
            key += tokens[index]
            if len(key) > max_len:
                break
            if key in keys:
                hits.add(key)
                if index == len(tokens) - 1:
                    suffixes.add(key)
    return hits, suffixes


def corroborate(
    first: str,
    free: str,
    words: str,
    verified_target: str,
    labels: tuple[str, ...],
) -> tuple[str, str]:
    """Compare Vosk and Whisper requests. A suggestion requires explicit user review."""
    clear = ("clear", "")
    if (
        not all(
            isinstance(s, str) and len(s) <= 2048
            for s in (first, free, words, verified_target)
        )
        or not isinstance(labels, tuple)
        or any(not isinstance(s, str) for s in labels)
    ):
        return clear
    names = [
        (key, label) for label in labels if (key := _words(label).replace(" ", ""))
    ]
    if (
        not first.strip()
        or not words.strip()
        or _unsafe(first, names)
        or _unsafe(words, names)
        or _unsafe(free, names, noisy=True)
    ):
        return clear

    target, explicit = _reading(first, names)
    if not target or (verified_target and verified_target != target):
        return clear

    free_label, free_request = _reading(free, names)
    whisper_label, whisper_request = _reading(words, names)
    if not explicit:
        # The scene grammar can lose the onset of a short question. A bare
        # label corroborates location only. Both unrestricted recognizers
        # must independently parse the request, including a verified target.
        if (
            free_request
            and whisper_request
            and free_label == whisper_label == verified_target == target
        ):
            return "final", target
        return clear
    if free_request and free_label and free_label != target:
        return clear
    # The free Vosk transcript is another decode of the SAME acoustic model.
    # Its garble is not an independent vote. Clear genuinely competing choices.
    if not free_label:
        mentioned, _ = _mentions(_words(free), names)
        if len(mentioned) >= 2:
            # An uncertain request verb can coexist with a clear sequence of
            # repairs. Each segment must end in the same single visible label.
            original = _REPAIR.split(_words(first))
            # The open vocabulary decoder sometimes spells “no” as “know”.
            # Treat that homophone as a boundary only in an existing repair,
            # and only for the corroborating transcript. Both primary readings
            # must still identify the requested target independently.
            companion = re.sub(r"\bknow i mean\b", "no i mean", _words(free))
            candidate = _REPAIR.split(companion)
            if len(original) < 2 or len(original) != len(candidate):
                return clear
            for a, b in zip(original, candidate, strict=True):
                left, left_tail = _mentions(a, names)
                right, right_tail = _mentions(b, names)
                if (
                    len(left) != 1
                    or not left == left_tail == right == right_tail
                    or _COMPOUND.search(b)
                ):
                    return clear

    if whisper_request:
        if whisper_label != target:
            return clear
        same_words = _words(first).replace(" ", "") == _words(words).replace(" ", "")
        # Two unrestricted decoders can agree verbatim even when the
        # scene grammar drops an article. All three must ground the label.
        same_free_words = (
            free_request
            and free_label == target
            and _words(free).replace(" ", "") == _words(words).replace(" ", "")
        )
        if same_words or same_free_words or verified_target == target:
            return "final", target
        return clear

    # A bare or garbled noun phrase can prompt a question, never finalize it.
    # An unknown token, unfinished repair or list of alternatives is inconclusive.
    text = _words(words)
    if "[" in words or "]" in words or _REPAIR.search(text) or _COMPOUND.search(text):
        return clear
    hits, tails = _mentions(text, names)
    key = _words(target).replace(" ", "")
    if hits == tails == {key}:
        return "suggest", target
    return clear
