"""Incremental, offline speech-to-highlight provider for the current shared scene."""

import json
import re

from duplex.stream_types import Scene, Update
from voice.activity import SpeechActivity

_RATE = 24000
_FRAME_BYTES = 2400
_REQUEST = re.compile(
    r"^(?:hey glide |glide )?(?:please )?(?:(?:could|can|would) you )?"
    r"(?:please )?(?:(?P<where>(?:show|tell) me where)|show(?: me)?|find(?: me)?|"
    r"highlight|locate|point to|"
    r"where is|where's|where can i find)(?= |$) *"
)
_CORRECTION = re.compile(r"\b(?:no i mean|i mean|actually|sorry|no)\b")
# Give likely competing speech its own paths in the scene-biased language model.
_COMPETITORS = (
    "do not",
    "don't",
    "never",
    "not",
    "stop",
    "cancel",
    "no thanks",
    "click",
    "press",
    "open",
    "launch",
    "delete",
    "remove",
    "close",
    "hide",
    "download",
    "send",
    "select",
    "type",
    "move",
    "and",
    "or",
    "then",
    "we were talking about",
    "i was looking at",
    "they said",
    "yesterday",
    "i can see",
    "i need to",
    "does the",
    "how do i",
    "is visible",
)
_RISKY = re.compile(
    r"\b(?:not|never|don't|cannot|can't|stop|cancel|click|press|open|"
    r"delete|remove|close|hide|download|send|launch|and then)\b"
)


def _words(text):
    return " ".join(
        re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("’", "'"))
    )


def _subject(text):
    """Return the entire requested noun phrase, including any unsupported words."""
    request = _REQUEST.match(text)
    if not request:
        return None
    target = text[request.end() :]
    parts = _CORRECTION.split(target)
    if len(parts) > 1:
        # A repair still belongs to the original request.
        target = _REQUEST.sub("", parts[-1].strip())
    target = target.removesuffix(" please").strip()
    if request.group("where"):
        target = target.removesuffix(" is").removesuffix(" are")
    return target


def _without_article(text):
    return re.sub(r"^(?:the|a|an) ", "", text)


def _index(labels, ambiguous=()):
    targets = {}
    for label in labels:
        name = _words(label)
        if name and len(name.split()) <= 8:
            targets[name] = label if name not in targets else None
    for label in ambiguous:
        name = _words(label)
        if name and len(name.split()) <= 8:
            # Keep blocked names in the recognizer's grammar so their sound
            # does not get forced onto a selectable label.
            targets[name] = None
    return targets


def _resolve(text, targets):
    if "[unk]" in text:
        return None
    target = _subject(text)
    if not target:
        return None
    # Commands and negation outside the named object invalidate the request.
    # An interface can legitimately have a label such as "Open Tabs".
    if _RISKY.search(text[: text.rfind(target)]):
        return None
    # Preserve a label with a leading article, including ambiguity with its bare form.
    matches = {targets[k] for k in (target, _without_article(target)) if k in targets}
    return matches.pop() if len(matches) == 1 else None


def _grammar(targets, *, conversational=False):
    heads = (
        "show me",
        "show",
        "find",
        "highlight",
        "point to",
        "locate",
        "where is",
        "where's",
        "where can i find",
    )
    phrases = {
        "[unk]",
        "hey glide",
        "glide please",
        "please show",
        "could you please",
        "can you find",
        "would you",
        "no i mean",
        "sorry",
        "actually the",
        "i mean the",
        "please",
        *_COMPETITORS,
    }
    phrases.update(head + " the" for head in heads)
    if conversational:
        phrases.update(
            (
                "where do i look for",
                "where should i look for",
                "where can i locate",
                "do you know where",
                "do you see where",
                "i was looking for",
                "i meant to say",
                "on second thought",
                "or rather",
                "point me to",
                "guide me to",
                "i need help finding",
                "help me locate",
                "would you be able to",
                "can i ask you to",
                "which one is",
                "which one of these is",
                "find my",
                "point me to my",
                "tell me where the",
                "show me where the",
                "would you mind",
                "do you mind",
                "showing me",
                "telling me where",
                "finding",
                "locating",
                "highlighting",
                "pointing to",
                "pointing at",
                "pointing out",
                "on this screen",
                "on the page",
                "in this window",
                "where to find",
                "where i can see",
                "where it says",
                "where it reads",
                "where can i see",
                "i was thinking of",
                "point out",
                "for me",
                "no wait",
                "i meant",
                "oh sorry",
                "make that",
                "find me a",
                "find me an",
                "find an",
                "can you tell me where",
                "could you tell me where",
            )
        )
    for label in targets:
        phrases.update((label, "the " + label, "find " + label, label + " please"))
        if conversational:
            phrases.update((label + " is", label + " are", "an " + label, "a " + label))
    return json.dumps(sorted(phrases))


class LocalStream:
    """One worker owns this instance. Audio and recognition state stay in memory."""

    _conversational_grammar = False

    def __init__(self, model, *, consent: bool):
        if consent is not True:
            raise PermissionError("Live audio recognition requires microphone consent.")
        self._model = model
        self._revision = None
        self._targets = {}
        self._scene_reader = self._open_reader = None
        self._activity = SpeechActivity()
        self._updates = []
        self._closed = False
        self._reset_turn()

    def _reset_turn(self):
        self._activity.reset()
        self._speaking = False
        self._quiet = self._frames = 0
        self._started = False
        self._preview = self._partial = ""
        self._segments = []
        self._open_words = []
        for reader in (self._scene_reader, self._open_reader):
            if reader is not None:
                reader.Reset()

    def scene(self, scene: Scene):
        if self._closed or self._revision == scene.revision:
            return
        self.interrupt()
        self._revision = scene.revision
        self._targets = _index(scene.labels, scene.ambiguous)
        self._load_readers()

    def _load_readers(self):
        from vosk import KaldiRecognizer, SetLogLevel

        # Vosk logs the dynamic grammar (including screen text) at its default level.
        SetLogLevel(-2)
        self._scene_reader = KaldiRecognizer(
            self._model,
            _RATE,
            _grammar(self._targets, conversational=self._conversational_grammar),
        )
        self._open_reader = KaldiRecognizer(self._model, _RATE)
        self._open_reader.SetWords(True)

    def _emit(self, kind, text=""):
        self._updates.append(Update(kind, text, self._revision))

    def _preview_label(self, text, *, finished):
        return _resolve(text, self._targets) or ""

    def _show(self, text, *, finished=False):
        if text != self._partial:
            self._partial = text
            self._emit("partial", text)
        label = self._preview_label(text, finished=finished)
        if label != self._preview:
            self._preview = label
            self._emit("preview" if label else "clear", label)

    def _finish(self):
        scene_tail = json.loads(self._scene_reader.FinalResult()).get("text", "")
        transcript = " ".join(filter(None, [*self._segments, scene_tail]))
        self._show(transcript, finished=True)
        label = _resolve(transcript, self._targets)
        self._open_words.extend(
            json.loads(self._open_reader.FinalResult()).get("result", [])
        )
        other = " ".join(word["word"] for word in self._open_words)
        # The constrained vocabulary can force a missing label onto visible text.
        # A confident, unrestricted reading of a different requested label vetoes it.
        other_subject = _subject(other)
        if label and other_subject:
            words = self._open_words[-len(other_subject.split()) :]
            if min(w["conf"] for w in words) >= 0.85 and _without_article(
                other_subject
            ).replace(" ", "") != _without_article(_words(label)).replace(" ", ""):
                label = None
        if _RISKY.search(other) and _resolve(other, self._targets) != label:
            label = None
        self._complete(transcript, other, label)
        self._reset_turn()

    def _complete(self, transcript, other, label):
        if label:
            self._emit("final", label)
        elif self._preview:
            self._emit("clear")
        self._emit("end")

    def _end_of_turn(self, rms, text, endpoint):
        quiet = rms <= 120
        self._quiet = self._quiet + 1 if quiet else 0
        incomplete = _subject(text) in ("", "the", "a", "an")
        return self._quiet >= (30 if incomplete else 16) or (
            endpoint and not quiet and not incomplete
        )

    def audio(self, pcm: bytes):
        if self._closed or self._revision is None:
            return
        if len(pcm) != _FRAME_BYTES:
            raise ValueError("Expected 50 ms of 24 kHz mono PCM16.")
        import numpy as np

        if not self._started:
            if not any(pcm):
                return
            self._started = True
            if self._scene_reader is None:
                self._load_readers()
        onset = self._activity.feed(pcm, _RATE)
        endpoint = self._scene_reader.AcceptWaveform(pcm)
        if endpoint:
            segment = json.loads(self._scene_reader.Result()).get("text", "")
            if segment:
                self._segments.append(segment)
        if self._open_reader.AcceptWaveform(pcm):
            self._open_words.extend(
                json.loads(self._open_reader.Result()).get("result", [])
            )
        partial = json.loads(self._scene_reader.PartialResult()).get("partial", "")
        text = " ".join(filter(None, [*self._segments, partial]))
        if not self._speaking and (onset or text):
            self._speaking = True
            self._emit("speech")
        if not self._speaking:
            return
        self._frames += 1
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        rms = (float(samples @ samples) / len(samples)) ** 0.5
        self._show(text)
        if self._end_of_turn(rms, text, endpoint):
            self._finish()
        elif self._frames >= 400:
            # A long monologue isn't a pointing request. Bound recognizer history.
            self.interrupt()
            self._emit("end")

    def poll(self) -> list[Update]:
        events, self._updates = self._updates, []
        return events

    def interrupt(self):
        self._updates.clear()
        if self._preview:
            self._emit("clear")
        # Kaldi Reset retains acoustic context. Drop both native decoders at
        # an interruption so a previous word cannot leak into the next turn.
        self._scene_reader = self._open_reader = None
        self._reset_turn()

    def close(self):
        self.interrupt()
        self._updates.clear()
        self._targets.clear()
        self._model = self._scene_reader = self._open_reader = None
        self._closed = True
