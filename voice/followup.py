"""Decode one local question after the speaker yields to microphone activity."""

import json
import re
from difflib import SequenceMatcher

from .rescue import slower_reading

# Commands can occur at the start of an endpoint or after a question.
_ACTION = (
    r"approve|allow|accept|confirm|run|execute|stop|cancel|resume|archive|pin|"
    r"download|create|write|make|add|move|find|show|open|click|close|delete|"
    r"erase|send|buy|change|submit"
)
_COMMAND_CLAUSE = re.compile(r"\b(?:and|then|please|glide) (?:" + _ACTION + r")\b")
_REVIEW_COMMAND = re.compile(
    r"(?:^|\b(?:and|then|please|glide) )(?:(?:can|could|would|will) you )?(?:"
    + _ACTION
    + r"|turn|press|select|enable|disable|type)\b"
)
_REPORTED_SPEECH = re.compile(r"\b(?:said|asked|quoted|repeat after me)\b")

_NEGATION = re.compile(
    r"n't\b|\b(?:not|no|never|none|nothing|neither|nor|nobody|nowhere|without|cannot)\b"
)

# These requests ask Glide to describe or interpret something. Restrict the
# verb after "you" so a polite request to operate the desktop stays excluded.
_READ_ONLY_REQUEST = re.compile(
    r"^(?:can|could|would) you (?:see|read|explain|tell me) "
)
_SUBJECT_QUESTION = re.compile(
    r"^(?:did|does|has|can) (?:it|this|that|these|those|the|there) "
)
# "Do" and "have" also open imperatives ("do this now", "have the app run").
# Limit these two to unambiguously interrogative personal subjects.
_PERSONAL_QUESTION = re.compile(r"^(?:do|did|does|has|have) (?:i|we|they|he|she) ")
_AUXILIARIES = {
    "can",
    "could",
    "did",
    "do",
    "does",
    "had",
    "has",
    "have",
    "is",
    "are",
    "was",
    "were",
}


def confident_utterance(result):
    words = result.get("result", ())
    return (
        bool(words)
        and [word.get("word") for word in words] == result.get("text", "").split()
        and all(
            word.get("conf", 0)
            >= (0.50 if word["word"] in {"a", "an", "the"} else 0.70)
            for word in words
        )
        and sum(word["conf"] for word in words) / len(words) >= 0.85
    )


def _question(result):
    if not confident_utterance(result):
        return None
    return _question_text(result["text"])


def _question_text(text):
    text = text.removeprefix("glide ")
    words = text.split()
    if not 2 <= len(words) <= 48 or len(text) > 640 or _COMMAND_CLAUSE.search(text):
        return None
    if words[0] in {
        "what",
        "what's",
        "where",
        "where's",
        "which",
        "how",
        "why",
        "when",
        "who",
        "who's",
        "is",
        "are",
        "was",
        "were",
    }:
        return text
    if (
        _READ_ONLY_REQUEST.match(text)
        or _SUBJECT_QUESTION.match(text)
        or _PERSONAL_QUESTION.match(text)
        or text.startswith(("do you see ", "have you seen ", "did you see "))
    ):
        return text
    return None


def _review_eligible(primary):
    text = primary.get("text", "")
    words = primary.get("result", ())
    return (
        2 <= len(words) <= 48
        and len(text) <= 640
        and [word.get("word") for word in words] == text.split()
        and sum(word.get("conf", 0) >= 0.70 for word in words) >= 2
        and not _REVIEW_COMMAND.search(text)
        and not _REPORTED_SPEECH.search(text)
    )


def _review_question(primary, alternate, heard):
    question = _question_text(heard)
    if not question or _REVIEW_COMMAND.search(heard) or _REPORTED_SPEECH.search(heard):
        return None
    original = primary["text"]
    for reading in (original, alternate.get("text", "")):
        if not reading:
            continue
        if (
            _REVIEW_COMMAND.search(reading)
            or _REPORTED_SPEECH.search(reading)
            or (
                reading != heard
                and (_NEGATION.search(reading) or _NEGATION.search(heard))
            )
        ):
            return None
    # An independent reading can recover an opening, or split a word
    # differently. Character overlap is sufficient only for an editable draft.
    overlap = SequenceMatcher(None, original.replace(" ", ""), heard.replace(" ", ""))
    if overlap.ratio() >= 0.70:
        return question
    return None


def _one_weak_difference(primary, heard):
    words = primary["result"]
    after = heard.split()
    if len(words) != len(after) or len(words) < 3:
        return False
    differences = [word for word, other in zip(words, after) if word["word"] != other]
    return len(differences) == 1 and differences[0].get("conf", 0) < 0.70


def _verified_question(primary, alternate, heard):
    """Submit only Vosk-scored words corroborated by the independent decoder."""
    before = primary["text"].split()
    after = heard.split()
    question = _question_text(heard)
    if not question:
        return None
    if before != after:
        # A weak interior disfluency or article may be spurious. Keep the
        # original full confidence requirement on every word being submitted.
        words = primary["result"]
        for i in range(1, len(before) - 1):
            if (
                before[i] in {"a", "an", "the", "it", "uh", "um"}
                and words[i].get("conf", 0) < 0.70
                and before[:i] + before[i + 1 :] == after
            ):
                return _question({"text": heard, "result": words[:i] + words[i + 1 :]})
        return None

    for result in (primary, alternate):
        words = result.get("result", ())
        if result.get("text") != heard or [w.get("word") for w in words] != after:
            continue
        # Independent agreement may resolve one marginal word. Keep a floor
        # on that word, require strong anchors and retain the mean-score gate.
        scores = [word.get("conf", 0) for word in words]
        if (
            min(scores) >= 0.40
            and sum(score < 0.70 for score in scores) <= 1
            and sum(scores) / len(scores) >= 0.85
        ):
            return question
    return None


def _retry_question(primary, model, rate, audio):
    original = primary.get("text", "")
    before = original.split()
    words = primary.get("result", ())
    if (
        not audio
        or not words
        or [word.get("word") for word in words] != before
        or sum(word.get("conf", 0) >= 0.70 for word in words) < 2
        or confident_utterance(primary)
        or _COMMAND_CLAUSE.search(original)
    ):
        return None, {}

    # Also consider a weakly recognized opening auxiliary ("have you ...").
    # Only a supported question about the unchanged remainder can qualify.
    weak_auxiliary = (
        len(before) >= 3
        and words[0].get("conf", 0) < 0.70
        and before[0] in _AUXILIARIES
        and before[1] == "you"
    )
    if not _question_text(original) and not weak_auxiliary:
        return None, {}
    alternate = slower_reading(model, rate, audio)
    answer = _question(alternate)
    if answer:
        after = alternate["text"].split()
        if before == after or (weak_auxiliary and before[1:] == after[1:]):
            return answer, alternate
        # The alternate may omit a weak article or expletive. Preserve every other
        # word in order, including the original opening and final content word.
        for index in range(1, len(before) - 1):
            if (
                before[index] in {"a", "an", "the", "it"}
                and words[index].get("conf", 0) < 0.70
                and before[:index] + before[index + 1 :] == after
            ):
                return answer, alternate
    return None, alternate


class Followup:
    """One endpoint per interruption. Reset to begin another capture."""

    def __init__(self, model, rate, verifier=None, *, probe=None, strict_review=False):
        self._strict_review = strict_review
        self._probe = probe
        self._verifier = verifier
        self._model = model
        self._rate = rate
        self._limit = 8 * rate * 2
        self.reset()

    def reset(self):
        from vosk import KaldiRecognizer

        # A new decoder also drops the previous utterance's speaker adaptation.
        self._decoder = KaldiRecognizer(self._model, self._rate)
        self._decoder.SetWords(True)
        self._audio = bytearray()
        self.suggestion = None
        self._received = 0
        self.expired = False

    def _decide(self, primary, audio):
        answer = _question(primary)
        alternate = {}
        if not answer:
            answer, alternate = _retry_question(primary, self._model, self._rate, audio)
        if answer and not self._strict_review:
            return answer, None
        if self._verifier is None or not audio or not _review_eligible(primary):
            return None, None

        heard = self._verifier(audio, self._rate)
        candidate = _review_question(primary, alternate, heard)
        if not candidate:
            return None, heard
        if answer:
            if answer == candidate:
                return answer, heard
        else:
            same_words = primary["text"].removeprefix("glide ") == candidate
            if not self._strict_review or same_words:
                answer = _verified_question(primary, alternate, heard)
                if answer:
                    return answer, heard
                # A substitution also needs a full, confident Vosk reread
                # that agrees word-for-word with the independent decoder.
                if _one_weak_difference(primary, heard):
                    if not alternate:
                        alternate = slower_reading(self._model, self._rate, audio)
                        if not _review_question(primary, alternate, heard):
                            return None, heard
                    if _question(alternate) == candidate:
                        return candidate, heard

        self.suggestion = candidate
        return None, heard

    def feed(self, data: bytes) -> str | None:
        if self.expired:
            return None
        self._received += len(data)
        # Cap the cost of a retry independently of the eight-second turn limit.
        if self._received <= 4 * self._rate * 2:
            self._audio.extend(data)
        else:
            self._audio.clear()
        if self._received <= self._limit and self._decoder.AcceptWaveform(data):
            self.expired = True
            primary = json.loads(self._decoder.Result())
            self._decoder = None
            audio, self._audio = self._audio, bytearray()
            answer, heard = self._decide(primary, audio)
            if self._probe is not None:
                # Compare only after the ordinary decision. No prompt or score
                # enters a recognizer or the automatic acceptance rules.
                if self._verifier is not None and audio and heard is None:
                    try:
                        heard = self._verifier(audio, self._rate)
                    except Exception:  # noqa: BLE001 - a failed comparison must preserve the original answer
                        heard = None
                self._probe(primary, heard)
            return answer
        if self._received >= self._limit:
            self._decoder = None
            self.expired = True
        return None
