"""Verify a completed 24 kHz steering utterance with one unrestricted local Whisper pass."""

import math
import os
import re
import unicodedata
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from threading import Lock

from voice.activity import SpeechActivity
from voice.question_verifier import QuestionVerifier, _whisper_samples, _whisper_text

from .steer_consensus import _reading, _unsafe
from .steer_consensus import _words as grounded_words
from .steer_typed import typed

_RATE = 24000
_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_MAX_SECONDS = 20
# These are rejection heuristics on decoder scores, not calibrated probabilities.
_MIN_SEGMENT = 0.70
_MIN_TOKEN = 0.20


def _words(text):
    return _TOKEN.findall(unicodedata.normalize("NFKC", text).replace("’", "'"))


def _context(labels):
    vocabulary = {}
    for label in labels:
        for word in _words(label):
            vocabulary.setdefault(word.casefold(), word)
    # Separating words prevents OCR lines from becoming example commands.
    return ", ".join(vocabulary[key] for key in sorted(vocabulary)[:80])


def _target(transcript, labels, prompt):
    heard = _whisper_text(transcript)
    if not heard or not labels:
        return ""
    # An OCR vocabulary recitation can sound confident even over weak audio.
    words = heard.split()
    if set(words).issubset({w.casefold() for w in _words(prompt)}) or len(words) > 80:
        return ""
    # Compare literal spellings, allowing a word boundary such as "tool bar".
    # Keep every colliding OCR location so the typed resolver rejects ties.
    spellings = defaultdict(list)
    for label in labels:
        spelling = "".join(_words(label)).casefold()
        if spelling:
            spellings[spelling].append(label)
    aliases = {}
    for i in range(len(words)):
        for n in range(1, min(8, len(words) - i) + 1):
            phrase = words[i : i + n]
            matches = spellings.get("".join(phrase))
            if matches:
                aliases[" ".join(phrase)] = matches
    candidates = tuple(alias for alias, locations in aliases.items() for _ in locations)
    query = heard.removeprefix("hey glide ").removeprefix("glide ")
    kind, name = typed(query, candidates)
    if kind in ("point", "circle") and len(aliases[name]) == 1:
        return aliases[name][0]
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
                # The binding persists overrides. Supply the entire current
                # vocabulary on every pass and clear it when the pass finishes.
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
                transcript = " ".join(s.text.strip() for s in segments).strip()
                if (
                    len(segments) != 1
                    or not _MIN_SEGMENT <= segments[0].probability <= 1
                ):
                    return transcript, ""
                label = _target(transcript, labels, prompt)
                if label and _confident_words(self._model):
                    return transcript, label
                return transcript, ""
        finally:
            self._lock.release()
