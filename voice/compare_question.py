"""Compare prompt-free readings of consenting diagnostic endpoints in memory."""

from time import perf_counter

from .followup import _NEGATION, _REPORTED_SPEECH, _REVIEW_COMMAND, _question_text
from .question_verifier import _whisper_samples, _whisper_text

_VARIANTS = ("stock", "padded_250ms", "speed_90pct", "context_768", "speed_110pct")


def _decode(verifier, samples, variant):
    import numpy as np

    if variant == "padded_250ms":
        samples = np.pad(samples, (4000, 4000))
    elif variant in ("speed_90pct", "speed_110pct"):
        speed = 0.9 if variant == "speed_90pct" else 1.1
        samples = np.interp(
            np.arange(0, len(samples), speed), np.arange(len(samples)), samples
        ).astype(np.float32)

    if not verifier._lock.acquire(blocking=False):
        return None, None, "busy"
    try:
        model = verifier._whisper
        if variant == "context_768":
            # pywhispercpp persists overrides supplied to transcribe(). Restore
            # this individual native parameter before anyone can use the model.
            previous = model._params.audio_ctx
            try:
                segments = model.transcribe(
                    samples, extract_probability=True, audio_ctx=768
                )
            finally:
                model._params.audio_ctx = previous
        else:
            segments = model.transcribe(samples, extract_probability=True)
    finally:
        verifier._lock.release()
    heard = _whisper_text(" ".join(segment.text for segment in segments))
    score = segments[0].probability if len(segments) == 1 else None
    question = _question_text(heard)
    if not question or _REVIEW_COMMAND.search(heard) or _REPORTED_SPEECH.search(heard):
        disposition = "rejected"
    elif _NEGATION.search(question) or score is None or not 0.80 <= score <= 1.0:
        disposition = "reviewed"
    else:
        disposition = "accepted"
    return heard, score, disposition


def compare(verifier, clips, expected, *, show_words=False, cancelled) -> dict:
    """Return one ordered row per variant and clip, with optional normalized words."""
    import numpy as np

    if len(clips) != len(expected):
        raise ValueError("Each clip needs one expected phrase.")
    report = {"variants": {name: [] for name in _VARIANTS}}
    if show_words is True:
        report["words"] = {name: [] for name in _VARIANTS}
    for i, (clip, phrase) in enumerate(zip(clips, expected, strict=True), 1):
        samples = None
        if clip is not None and not cancelled.is_set():
            pcm, rate = clip
            if (
                isinstance(rate, int)
                and 8000 <= rate <= 192000
                and len(pcm) % 2 == 0
                and rate // 2 <= len(pcm) <= 8 * rate
            ):
                samples = _whisper_samples(
                    np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768, rate
                )
        for name in _VARIANTS:
            heard = score = exact = elapsed = None
            if cancelled.is_set():
                disposition = "cancelled"
            elif samples is None:
                disposition = "no_clip"
            else:
                start = perf_counter()
                try:
                    heard, score, disposition = _decode(verifier, samples, name)
                except Exception:  # noqa: BLE001 - never log audio or native error text
                    disposition = "error"
                elapsed = round(1000 * (perf_counter() - start), 2)
                if cancelled.is_set():
                    heard = score = None
                    disposition = "cancelled"
                elif heard is not None:
                    # The expected phrase enters only the post-decode comparison.
                    exact = bool(heard) and heard == _whisper_text(phrase)
            report["variants"][name].append(
                {
                    "trial": i,
                    "elapsed_ms": elapsed,
                    "exact": exact,
                    "disposition": disposition,
                    "score": float(score)
                    if score is not None and np.isfinite(score)
                    else None,
                }
            )
            if show_words is True:
                report["words"][name].append(heard)
    return report
