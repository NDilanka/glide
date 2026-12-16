"""Paced validation-only eSpeak NG transfer panel for automatic voice review.

The first pass renders a fixed panel in three built-in English voice profiles.
Recognition receives shuffled opaque IDs, PCM and one scene. Scoring opens the
answer key only after all predictions have been collected. Nothing is recorded
from a microphone. Run with --model and --question-model pointing at local files.
"""

import argparse
import hashlib
import io
import json
import random
import subprocess
import wave
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic, sleep

from .stream_types import Scene

VOICES = ("en-us+m2", "en-gb-scotland+f4", "en-029")
LABELS = ("Calendar", "Garden", "Library", "Music", "Travel", "Weather")
AMBIGUOUS = ("History",)
WPM = 158
SEED = 20261216
# Group, clauses, pause in milliseconds, permitted initial preview, expected final.
CASES = (
    ("direct", ("Could you show me the garden?",), 0, "", "Garden"),
    ("direct", ("Where can I find the calendar?",), 0, "", "Calendar"),
    ("direct", ("Point to the library please.",), 0, "", "Library"),
    (
        "repair",
        ("Show me the music.", "Actually the weather."),
        350,
        "Music",
        "Weather",
    ),
    ("repair", ("Find the library.", "No, I mean travel."), 650, "Library", "Travel"),
    (
        "repair",
        ("Where is the garden?", "Sorry, show me the music."),
        900,
        "Garden",
        "Music",
    ),
    ("negative", ("Do not show me the garden.",), 0, "", ""),
    ("retraction", ("Show me the music.", "Actually never mind."), 850, "Music", ""),
    ("alternative", ("Where can I find the calendar or the library?",), 0, "", ""),
    ("action", ("Open the weather.",), 0, "", ""),
    ("reported", ("She asked me to find the library.",), 0, "", ""),
    ("absent", ("Point to the gallery please.",), 0, "", ""),
    ("duplicate", ("Could you show me the history?",), 0, "", ""),
    ("addition", ("Find the library.", "And send it."), 600, "Library", ""),
)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(obj):
    return _sha(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def _clause(text, profile):
    import numpy as np

    from voice.challenge import _resample

    wav = subprocess.check_output(
        ["espeak-ng", "--stdout", "-v", profile, "-s", str(WPM), text]
    )
    with wave.open(io.BytesIO(wav)) as stream:
        if stream.getnchannels() != 1 or stream.getsampwidth() != 2:
            raise ValueError("Expected local mono PCM16 synthesis.")
        samples = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
        signal = _resample(samples, stream.getframerate(), 24000)
    active = np.flatnonzero(np.abs(signal.astype(np.int32)) > 60)
    if not len(active):
        raise ValueError("The synthesizer returned silence.")
    return signal[max(0, active[0] - 600) : active[-1] + 601].astype("<i2").tobytes()


def prepare():
    import numpy as np

    rng = random.Random(SEED)
    clips = []
    key = {}
    for profile in VOICES:
        for kind, clauses, gap, initial, target in CASES:
            ident = rng.randbytes(16).hex()
            body = bytes(gap * 48).join(_clause(clause, profile) for clause in clauses)
            pcm = bytes(14400) + body + bytes(96000)
            pcm += bytes(-len(pcm) % 2400)
            active = np.flatnonzero(
                np.abs(np.frombuffer(pcm, dtype="<i2").astype(np.int32)) > 60
            )
            key[ident] = (profile, kind, initial, target, int(active[-1]) + 1)
            clips.append((ident, pcm))
    rng.shuffle(clips)
    return clips, key


def _record(worker, scene, pcm):
    worker.begin(scene, consent=True)
    until = monotonic() + 15
    while not worker.ready:
        if monotonic() > until:
            worker.stop()
            return "start_timeout", []
        sleep(0.01)
    start = monotonic()
    frames = 0
    events = []
    status = "timeout"
    while monotonic() < start + len(pcm) / 48000 + 10:
        if monotonic() - start >= (frames + 1) * 0.05:
            data = pcm[frames * 2400 : (frames + 1) * 2400] or bytes(2400)
            if not worker.send(scene.revision, frames, data):
                status = "gap"
                break
            frames += 1
        for event in worker.poll():
            if event.revision != scene.revision:
                continue
            if event.kind in ("preview", "suggest", "final"):
                events.append((event.kind, event.text, frames))
            elif event.kind in ("end", "gap", "stopped", "error"):
                status = event.kind
        if status != "timeout":
            break
        sleep(0.003)
    worker.stop()
    return status, events


def predict(clips, models):
    from .review_stream import ReviewStream
    from .steering import Steering

    worker = Steering(lambda: ReviewStream(*models, consent=True))
    try:
        return {
            ident: _record(
                worker, Scene(i, b"local synthetic scene", LABELS, AMBIGUOUS), pcm
            )
            for i, (ident, pcm) in enumerate(clips, 1)
        }
    finally:
        worker.close()
        worker.wait_closed()


def score(key, predictions):
    if predictions.keys() != key.keys():
        raise ValueError("Every frozen clip needs a prediction, including failures.")
    total = Counter()
    voices = defaultdict(Counter)
    kinds = defaultdict(Counter)
    rows = []
    for ident, (status, events) in predictions.items():
        voice, kind, initial, target, last = key[ident]
        finals = [label for e, label, _ in events if e == "final"]
        suggestions = [label for e, label, _ in events if e == "suggest"]
        previews = [label for e, label, _ in events if e == "preview"]
        counts = Counter(
            clips=1,
            positives=int(bool(target)),
            controls=int(not target),
            correct_final=int(bool(target) and finals == [target] and status == "end"),
            missed_positive=int(bool(target) and finals != [target]),
            wrong_final=int(any(label != target for label in finals)),
            control_final=int(not target and bool(finals)),
            control_suggestion=int(not target and bool(suggestions)),
            wrong_suggestion=int(any(label != target for label in suggestions)),
            control_abstained=int(
                not target and status == "end" and not (finals or suggestions)
            ),
            early_final=int(
                any(e == "final" and n * 1200 < last for e, _, n in events)
            ),
            clip_with_preview=int(bool(previews)),
            clip_with_wrong_preview=int(
                any(label not in (initial, target) for label in previews)
            ),
            control_with_preview=int(not target and bool(previews)),
            failed_or_timed_out=int(status != "end"),
            ended=int(status == "end"),
        )
        total.update(counts)
        voices[voice].update(counts)
        kinds[kind].update(counts)
        rows.append(dict(id=ident, voice=voice, kind=kind, status=status, **counts))
    return {"summary": total, "by_voice": voices, "by_kind": kinds, "rows": rows}


def main():
    from native.web_control.voice_review import load_models
    from voice.check_generalization import model_digest

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--question-model", required=True, type=Path)
    parser.add_argument("--review-parakeet", type=Path)
    args = parser.parse_args()
    clips, key = prepare()
    hashes = [{"id": ident, "sha256": _sha(pcm)} for ident, pcm in clips]
    models = load_models(
        args.model, args.question_model, review_parakeet=args.review_parakeet
    )
    predictions = predict(clips, models)
    report = score(key, predictions)
    if args.review_parakeet:
        from .parakeet import _ASSETS

        report["parakeet_assets"] = _ASSETS
    print(
        json.dumps(
            dict(
                fixture="glide-espeak-transfer-v1",
                synthetic=True,
                paced=True,
                validation_only=True,
                espeak=subprocess.check_output(["espeak-ng", "--version"], text=True)
                .split("  Data")[0]
                .strip(),
                input_sha256=_digest(hashes),
                vosk_sha256=model_digest(args.model),
                whisper_sha256=model_digest(args.question_model),
                **report,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
