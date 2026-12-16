"""Optional independent reading of a complete, locally authorized review turn."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock

from .steer_consensus import (
    _COMPOUND,
    _REPAIR,
    _mentions,
    _reading,
    _unsafe,
    _words,
    corroborate,
)

_CLEAR = ("clear", "")


@dataclass(frozen=True, slots=True)
class PairedTarget:
    """Evidence for exactly one Future. Only the ordinary transcript may surface."""

    primary: str = field(repr=False)
    independent: str = field(repr=False)


class PairedVerifier:
    """Run distinct local models on the same bytes. Never queue stopped turns."""

    def __init__(self, verifier, transcriber):
        self._primary = verifier
        self._secondary = transcriber
        self._busy = Lock()

    def verify(self, pcm, labels):
        if not self._busy.acquire(blocking=False):
            return "", ""
        try:
            # This method is itself called off the audio and UI threads.
            # Only the primary may receive vocabulary from the screen.
            with ThreadPoolExecutor(max_workers=1) as worker:
                extra = worker.submit(self._secondary.transcribe, pcm)
                words, label = self._primary.verify(pcm, labels)
                transcript = extra.result()
            if (
                not all(
                    type(s) is str and len(s) <= 2048
                    for s in (words, label, transcript)
                )
                or not words.strip()
                or not transcript.strip()
            ):
                return "", ""
            return words, PairedTarget(label, transcript)
        finally:
            self._busy.release()


def _consistent_live(text, names, key, allowed):
    """A noisy streaming read may omit a noun but cannot introduce a competing one."""
    normalized = _words(text)
    if not normalized or "[" in normalized or "]" in normalized:
        return False
    parsed, _ = _reading(text, names)
    if parsed and _words(parsed).replace(" ", "") != key:
        return False
    mentioned, tails = _mentions(normalized, names)
    if not mentioned <= allowed or tails - {key}:
        return False
    # Extra instructions and unfinished corrections cannot be hidden in garble.
    last = _REPAIR.split(normalized)[-1].strip()
    if not last or _COMPOUND.search(normalized):
        return False
    last_mentions, _ = _mentions(last, names)
    return not last_mentions or last_mentions == {key}


def combine(scene, free, words, pair, labels, primary_result):
    """Review only. No extra vote from another decode of the same acoustic model."""
    alternate = pair.independent
    if not all(
        type(s) is str and len(s) <= 2048
        for s in (scene, free, words, pair.primary, alternate)
    ):
        return _CLEAR
    if not words.strip() or not alternate.strip():
        return _CLEAR
    names = [(_words(s).replace(" ", ""), s) for s in labels]
    if _unsafe(alternate, names):
        return _CLEAR
    independent, requested = _reading(alternate, names)
    if primary_result[0] != "clear":
        # Do not mistake an ungrounded correction or an ambiguous second
        # request for agreement. A garbled initial noun is harmless only if
        # the final repair itself still names the proposed target.
        if not independent:
            normalized = _words(alternate)
            parts = _REPAIR.split(normalized)
            if len(parts) != 2 or _COMPOUND.search(normalized):
                return _CLEAR
            independent, _ = _reading(parts[-1].strip(), names)
        if not independent or independent != primary_result[1]:
            return _CLEAR
        return primary_result

    # Recovery needs two different full-utterance models to agree verbatim,
    # including every repair. Neither a label alone nor a majority suffices.
    if (
        not requested
        or not independent
        or _words(words) != _words(alternate)
        or _unsafe(scene, names)
        or _unsafe(free, names)
        or _unsafe(words, names)
    ):
        return _CLEAR
    if corroborate(alternate, "", words, pair.primary, labels) != (
        "final",
        independent,
    ):
        return _CLEAR
    key = _words(independent).replace(" ", "")
    allowed, _ = _mentions(_words(alternate), names)
    if not all(_consistent_live(t, names, key, allowed) for t in (scene, free)):
        return _CLEAR
    if not any(key in _mentions(_words(t), names)[1] for t in (scene, free)):
        return _CLEAR
    return "final", independent
