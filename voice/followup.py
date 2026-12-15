"""Decode one local question after the speaker yields to microphone activity."""

import json
import re

# Reject a question followed by an additional imperative in the same endpoint.
_COMMAND_CLAUSE = re.compile(
    r"\b(?:and|then|please|glide) (?:approve|allow|accept|confirm|run|execute|"
    r"stop|cancel|resume|archive|pin|download|create|write|make|add|move|find|"
    r"show|open|click|close|delete|send|buy|change|submit)\b"
)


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
    text = result["text"].removeprefix("glide ")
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
    if text.startswith(
        (
            "can you see ",
            "can you read ",
            "do you see ",
            "does it ",
            "does this ",
            "does the ",
        )
    ):
        return text
    return None


class Followup:
    """One endpoint per interruption. Reset to begin another capture."""

    def __init__(self, model, rate):
        self._model = model
        self._rate = rate
        self._limit = 8 * rate * 2
        self.reset()

    def reset(self):
        from vosk import KaldiRecognizer

        # A new decoder also drops the previous utterance's speaker adaptation.
        self._decoder = KaldiRecognizer(self._model, self._rate)
        self._decoder.SetWords(True)
        self._received = 0
        self.expired = False

    def feed(self, data: bytes) -> str | None:
        if self.expired:
            return None
        self._received += len(data)
        if self._received <= self._limit and self._decoder.AcceptWaveform(data):
            self.expired = True
            return _question(json.loads(self._decoder.Result()))
        if self._received >= self._limit:
            self._decoder = None
            self.expired = True
        return None
