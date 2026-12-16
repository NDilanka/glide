"""Ground separately decoded, finalized transcripts in one current screen's labels."""

import re
import unicodedata

# Anchor requests at the start. In particular a gerund only establishes intent
# after a directed question ("would you mind showing ...").
_DIRECT = (
    r"(?:(?:show|tell|remind) me where|show(?: me)?|find(?: me)?|locate|"
    r"highlight|point (?:me to|to|at|out)|circle|draw a circle (?:around|on))"
)
_GERUND = (
    r"(?:(?:showing|telling|reminding) me where|showing(?: me)?|finding(?: me)?|"
    r"locating|highlighting|pointing (?:me to|to|at|out)|circling)"
)
_SURFACE = r"(?:on (?:this|the) (?:screen|page)|in (?:this|the) window)"
_WHERE = rf"where(?: {_SURFACE})? (?:is|are|(?:can|could|do|would) i (?:find|see))"
_EMBEDDED = re.compile(r"^(?:(?:to|i can|i could) (?:see|find)|it (?:reads|says)) ")
_REQUEST = re.compile(
    r"^(?:hey glide |glide )?(?:please )?(?:"
    r"(?:(?:would|do) you mind )"
    + _GERUND
    + r"|(?:(?:could|can|would|will) you )?(?:please )?(?:"
    + _DIRECT
    + rf"|help me (?:find|locate)|where's|{_WHERE}))(?= |$) *"
)

# A standalone "no" may negate the request. Require an explicit repair marker.
_REPAIR = re.compile(
    r"\b(?:oh )?(?:(?:wait|actually|sorry) i was thinking of|"
    r"(?:no )?(?:actually|sorry)(?: i meant?)?|no wait(?: i meant?)?|"
    r"wait i meant?|(?:no )?i meant?|make that)\b"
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


def _name(subjects, names):
    matches = _matches(subjects, names)
    return matches[0] if len(matches) == 1 else ""


def _subjects(subject, request):
    # Preserve the literal label as a candidate, including any ambiguity with
    # a label ending in a polite adjunct or the copula of an embedded question.
    subjects = {
        subject.removesuffix(ending)
        for ending in ("", " please", " for me", " for me please", " please for me")
    }
    if request[0].strip().endswith("me where"):
        # "Show me where X is" and "show me where to find X" are distinct
        # constructions. A trailing copula applies only to the former.
        for text in tuple(subjects):
            if _EMBEDDED.match(text):
                subjects.add(_EMBEDDED.sub("", text, count=1))
            else:
                subjects.add(re.sub(r" (?:is|are)$", "", text))
    return subjects


def _reading(raw, names):
    """Return the unique grounded label and whether the transcript requested it."""
    if len(raw) > 2048 or any(mark in raw for mark in "[](){}<>♪♫"):
        return "", False
    text = _words(raw)
    segments = _REPAIR.split(text)
    if any(_VETO.search(part) or _ACTION.search(part) for part in segments):
        return "", False
    request = _REQUEST.match(segments[0])
    if request is None:
        # A clipped noun phrase can corroborate a label but cannot establish intent.
        return (_name((text,), names) if len(segments) == 1 else ""), False
    if len(segments) > 1 and _matches(_subjects(text[request.end() :], request), names):
        # A literal control name contains the apparent repair. Either reading
        # could be intended, so neither location is safe to select.
        return "", False
    subject = segments[0][request.end() :].strip()
    for correction in segments[1:]:
        if subject not in ("", "the", "a", "an") and not _name(
            _subjects(subject, request), names
        ):
            return "", False
        correction = correction.strip()
        updated = _REQUEST.match(correction)
        if updated:
            request = updated
            subject = correction[updated.end() :].strip()
        else:
            subject = correction
    return _name(_subjects(subject, request), names), True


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


def _unsafe(raw, names, *, noisy=False):
    text = _words(raw)
    veto = _NEGATIVE if noisy else _VETO
    for part in _REPAIR.split(text):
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
