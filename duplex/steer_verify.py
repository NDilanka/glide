"""Verify a completed 24 kHz steering utterance with unrestricted local Whisper recognition."""

import math
import os
import re
import unicodedata
from contextlib import ExitStack
from pathlib import Path
from threading import Lock

from voice.activity import SpeechActivity
from voice.question_verifier import QuestionVerifier, _whisper_samples, _whisper_text

from .steer_consensus import _COMPOUND, _REPAIR, _REQUEST, _reading, _unsafe
from .steer_consensus import _words as grounded_words

_RATE = 24000
_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_MAX_SECONDS = 20
# These are rejection heuristics on decoder scores, not calibrated probabilities.
_MIN_SEGMENT = 0.70
_MIN_TOKEN = 0.20


def _words(text):
    return _TOKEN.findall(unicodedata.normalize("NFKC", text).replace("’", "'"))


def _content_words(text):
    return [
        word for word in grounded_words(text).split() if word not in ("a", "an", "the")
    ]


def _context(labels):
    words = {}
    terms = {}
    for label in labels:
        tokens = _words(label)
        for word in tokens:
            words.setdefault(word.casefold(), word)
        phrase = " ".join(tokens)
        # Preserve short label names as pronunciation context. Commands,
        # repairs, punctuation and multiline OCR contribute separate words.
        if (
            1 < len(tokens) <= 3
            and phrase == label.strip()
            and not _REPAIR.search(phrase.casefold())
            and not _unsafe(phrase, ())
            and not any(
                _REQUEST.match(" ".join(tokens[i:]).casefold())
                for i in range(len(tokens))
            )
        ):
            terms.setdefault(phrase.casefold(), phrase)
        else:
            for word in tokens:
                terms.setdefault(word.casefold(), word)
    # On large scenes retain the original distinct-word vocabulary budget.
    if sum(len(term.split()) for term in terms) > 80:
        terms = words
    return ", ".join(terms[key] for key in sorted(terms)[:80])


def _target(transcript, labels, prompt):
    heard = _whisper_text(transcript)
    if not heard or not labels:
        return ""
    # An OCR vocabulary recitation can sound confident even over weak audio.
    words = heard.split()
    if set(words).issubset({w.casefold() for w in _words(prompt)}) or len(words) > 80:
        return ""
    # Spoken locators include indirect questions and conversational repairs.
    # Resolve them against every original OCR label to preserve collisions.
    names = [(grounded_words(label).replace(" ", ""), label) for label in labels]
    if _unsafe(transcript, names):
        return ""
    label, explicit = _reading(transcript, names)
    return label if explicit else ""


def _samples(pcm):
    import numpy as np

    if (
        not isinstance(pcm, bytes)
        or len(pcm) % 2
        or not _RATE // 2 <= len(pcm) <= 2 * _RATE * _MAX_SECONDS
    ):
        return None
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    audio -= np.median(audio)
    peak = float(np.max(np.abs(audio)))
    if peak < 60:
        return None
    audio *= min(8.0, 24576.0 / peak)
    # Remove only near-digital silence. Preserve the beginning of a quiet
    # negative or correction even when a later word is much louder.
    block = _RATE // 50
    windows = np.pad(audio, (0, -len(audio) % block)).reshape(-1, block)
    active = np.flatnonzero(np.mean(windows**2, axis=1) > 4)
    if not len(active):
        return None
    audio = audio[max(0, (active[0] - 10) * block) : (active[-1] + 11) * block]
    detector = SpeechActivity()
    wave = np.rint(audio).astype("<i2").tobytes()
    if not any(
        detector.feed(wave[i : i + 2400], _RATE)
        for i in range(0, len(wave) - 2399, 2400)
    ):
        return None
    return _whisper_samples(audio / 32768, _RATE)


def _dll_dirs():
    if os.name != "nt":
        return ()
    from importlib.metadata import distribution
    from importlib.util import find_spec

    package = distribution("pywhispercpp")
    paths = {
        Path(package.locate_file(f)).resolve().parent
        for f in package.files or ()
        if str(f).lower().endswith(".dll")
    }
    # Some unpacked Windows wheels keep the DLLs adjacent to the extension.
    native = find_spec("_pywhispercpp")
    if native and native.origin:
        root = Path(native.origin).resolve().parent
        paths.update(p for p in (root, root / "pywhispercpp.libs") if p.is_dir())
    return tuple(sorted(p for p in paths if p.is_dir()))


def _load_dlls(paths):
    stack = ExitStack()
    try:
        for path in paths:
            stack.enter_context(os.add_dll_directory(str(path)))
    except Exception:
        stack.close()
        raise
    return stack


def _confident_words(model):
    import _pywhispercpp as native

    ctx = model._ctx
    end = native.whisper_token_eot(ctx)
    found = False
    for i in range(native.whisper_full_n_tokens(ctx, 0)):
        if native.whisper_full_get_token_id(ctx, 0, i) >= end:
            continue
        try:
            text = native.whisper_full_get_token_text(ctx, 0, i)
        except UnicodeDecodeError:
            return False
        if any(char.isalnum() for char in text):
            score = native.whisper_full_get_token_p(ctx, 0, i)
            if not _MIN_TOKEN <= score <= 1:
                return False
            found = True
    return found


class Verifier:
    """Use the existing digest-checked Whisper model with per-utterance OCR context."""

    def __init__(self, path: Path):
        path = Path(path).expanduser()
        if not path.is_file():
            raise FileNotFoundError("Provide a local Whisper GGML file.")
        self._paths = _dll_dirs()
        with _load_dlls(self._paths):
            self._model = QuestionVerifier(path)._whisper
        self._lock = Lock()

    def _decode(self, samples, labels, prompt):
        # The binding persists overrides across utterances.
        try:
            segments = self._model.transcribe(
                samples,
                extract_probability=True,
                initial_prompt=prompt,
                audio_ctx=max(384, math.ceil(len(samples) / 320) + 16),
                max_tokens=96,
                no_context=True,
            )
        finally:
            self._model._params.initial_prompt = ""
        text = " ".join(s.text.strip() for s in segments).strip()
        if len(segments) != 1 or not 0 <= segments[0].probability <= 1:
            return text, "", False
        label = _target(text, labels, prompt)
        supported = (
            bool(label)
            and segments[0].probability >= _MIN_SEGMENT
            and _confident_words(self._model)
        )
        return text, label, supported

    def verify(self, pcm: bytes, labels: tuple[str, ...]) -> tuple[str, str]:
        """Return the transcript for review and the unique grounded target, if accepted."""
        if (
            type(labels) is not tuple
            or len(labels) > 256
            or any(type(label) is not str or len(label) > 160 for label in labels)
        ):
            return "", ""
        samples = _samples(pcm)
        if samples is None or not self._lock.acquire(blocking=False):
            return "", ""
        try:
            prompt = _context(labels)
            with _load_dlls(self._paths):
                text, label, supported = self._decode(samples, labels, prompt)
                if supported or not label:
                    return text, label if supported else ""
                # Title case in headings is optional in spoken sentence context.
                # Keep initials and mixed-case names in their original spelling.
                sentence_case = _TOKEN.sub(
                    lambda m: (
                        m[0].lower() if len(m[0]) > 1 and m[0].istitle() else m[0]
                    ),
                    prompt,
                )
                if sentence_case != prompt:
                    second, other, supported = self._decode(
                        samples, labels, sentence_case
                    )
                    # A retry can supply a missed article while retaining the
                    # substantive words of the complete request and its repairs.
                    if (
                        supported
                        and other == label
                        and _content_words(text) == _content_words(second)
                    ):
                        return second, label
                    if (
                        (other and other != label)
                        or _unsafe(second, ())
                        or (not other and _COMPOUND.search(grounded_words(second)))
                    ):
                        return "", ""
                return text, ""
        finally:
            self._lock.release()
