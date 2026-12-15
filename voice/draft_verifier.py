"""Rescore uncertain catalog utterances against a small local grammar."""

import json


class DraftVerifier:
    """Both decoders must agree on the complete sequence of words."""

    def __init__(self, model, rate, phrases):
        from vosk import KaldiRecognizer

        self.phrases = phrases
        # Competing rejection words and unknown audio stay available to Vosk.
        grammar = sorted(phrases) + [
            "do not never",
            "did you say",
            "he said",
            "she said",
            "maybe",
            "flight slide light guide",
            "in floral",
            "then coral",
            "archive headless",
            "download laminate",
            "down low lemon",
            "down low basil",
            "down low mocha",
            "archived atlas",
            "pinned coral",
            "pin carl",
            "don't",
            "please don't",
            "[unk]",
        ]
        self.decoder = KaldiRecognizer(model, rate, json.dumps(grammar))
        self.decoder.SetWords(True)
        self.limit = 2 * rate * 5
        self.lead_limit = rate  # half a second of mono int16 pre-roll
        self.clear()

    def clear(self):
        self.data = bytearray()
        self.overflow = False
        self.leading = True

    def feed(self, data, quiet):
        if self.leading and quiet:
            self.data.extend(data)
            if len(self.data) > self.lead_limit:
                del self.data[: -self.lead_limit]
            return
        self.leading = False
        if not self.overflow:
            if len(self.data) + len(data) > self.limit:
                self.data.clear()
                self.overflow = True
            else:
                self.data.extend(data)

    def finish(self, result, already_confident):
        data, overflow = self.data, self.overflow
        self.clear()
        text = result.get("text", "")
        if overflow or not data or already_confident or text not in self.phrases:
            return False
        words = result.get("result", [])
        if (
            not words
            or [w.get("word") for w in words] != text.split()
            or min(w.get("conf", 0) for w in words) < 0.40
        ):
            return False
        self.decoder.Reset()
        endpoint = self.decoder.AcceptWaveform(bytes(data))
        other = json.loads(
            self.decoder.Result() if endpoint else self.decoder.FinalResult()
        )
        scores = other.get("result", [])
        return (
            other.get("text") == text
            and [w.get("word") for w in scores] == text.split()
            and min(w.get("conf", 0) for w in scores) >= 0.85
        )
