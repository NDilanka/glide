"""Compare automatic review endpoints on generated English speech and room noise.

Run with --model pointing to a local Vosk model. Requires FFmpeg with Flite,
eSpeak NG and NumPy. All synthesis, paired replay and scoring stay in memory.
"""

import argparse
import hashlib
import json
import random
import subprocess
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from .check_steer_holdout import Case, _clip
from .review_stream import ReviewStream
from .stream_types import Scene

VOICES = (
    "flite:slt",
    "flite:rms",
    "flite:awb",
    "flite:kal",
    "espeak:en-us",
    "espeak:en-gb",
)
LABELS = (
    "Calendar",
    "Library",
    "Weather",
    "Garden",
    "Music",
    "Travel",
    "Notebook",
    "Pictures",
)
HEADS = (
    "point to the",
    "show me the",
    "find the",
    "highlight the",
    "please show the",
    "where is the",
    "could you find the",
    "show the",
)
REPAIRS = ("actually the", "no i mean the", "sorry the", "i mean the")
CONTROLS = (
    ("cancel", ("actually never mind", "wait cancel that", "stop right there")),
    (
        "negate",
        ("no do not show that", "actually please do not", "never show that one"),
    ),
    ("alternatives", ("or the {}", "or maybe the {}", "or instead the {}")),
    ("other_action", ("then open the {}", "and click the {}", "and delete the {}")),
)
GAPS = (40, 185, 320, 475, 620, 780, 915, 1040)
FRESH = (
    ("show me the inbox", "no i mean the schedule"),
    ("find the reading list", "actually the inbox please"),
    ("where is the schedule", "wait do not show me that"),
    ("highlight the contact list", "actually never mind"),
    ("show the reading list", "or the contact list"),
    ("locate the inbox", "then open the schedule"),
)


@dataclass(frozen=True)
class Trial:
    ident: str
    cohort: str
    kind: str
    noise: int
    labels: tuple[str, ...]
    last_sample: int
    branch_sample: int | None
    pcm: bytes = field(repr=False)


@lru_cache(maxsize=160)
def _clause(voice, words):
    import numpy as np

    family, speaker = voice.split(":")
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-nostdin",
        "-threads",
        "1",
        "-filter_threads",
        "1",
    ]
    wave = None
    if family == "flite":
        cmd.extend(["-f", "lavfi", "-i", f"flite=voice={speaker}:text={words}"])
    else:
        wave = subprocess.check_output(
            ["espeak-ng", "-v", speaker, "-s", "155", "--stdout", words]
        )
        cmd.extend(["-f", "wav", "-i", "pipe:0"])
    pcm = subprocess.check_output(
        [*cmd, "-ar", "24000", "-ac", "1", "-f", "s16le", "pipe:1"], input=wave
    )
    signal = np.frombuffer(pcm, "<i2").astype(float)
    active = np.flatnonzero(np.abs(signal) > 32)
    return signal[max(0, active[0] - 120) : active[-1] + 121]


def _add_noise(signal, level, seed):
    import numpy as np

    noise = np.random.default_rng(seed).normal(0, level, len(signal))
    return (signal + noise).round().clip(-32768, 32767).astype("<i2").tobytes()


def _pairs():
    import numpy as np

    for v, voice in enumerate(VOICES):
        for j, label in enumerate(LABELS):
            number = len(LABELS) * v + j
            other = LABELS[(j + 1 + v) % len(LABELS)]
            scene = [label, other, *(s for s in LABELS if s not in (label, other))][:5]
            random.Random(81190 + number).shuffle(scene)
            gap = GAPS[(j + 3 * v) % 8]
            level = (0, 0, 55, 175)[(j + 2 * v) % 4]
            head = _clause(voice, HEADS[(j + v) % 8] + " " + label.lower())
            prefix = np.concatenate(
                (np.zeros((250 + number * 17 % 49) * 24), head, np.zeros(gap * 24))
            )
            repair = (j + 2 * v) % 3 == 0
            kind, suffixes = CONTROLS[(j + v) % 4]
            for role, intent, suffix in (
                (
                    "positive",
                    "repair" if repair else "direct",
                    REPAIRS[(v + j) % 4] + " " + other.lower() if repair else "",
                ),
                ("control", kind, suffixes[(j + 2 * v) % 3].format(other.lower())),
            ):
                tail = _clause(voice, suffix) if suffix else np.empty(0)
                signal = np.concatenate((prefix, tail, np.zeros(2300 * 24)))
                signal = np.pad(signal, (0, -len(signal) % 1200))
                pcm = _add_noise(signal, level, 59923 + number)
                trial = Trial(
                    f"{number:02}-{role}",
                    "pairs",
                    intent,
                    level,
                    tuple(scene),
                    len(prefix) + len(tail) if suffix else len(prefix) - gap * 24,
                    len(prefix) if suffix else None,
                    pcm,
                )
                yield trial
                if role == "control" and level:
                    # Preserve original clauses and noise byte-for-byte. Only the
                    # middle of the pause receives additional seeded room noise.
                    added = (1150 - gap) * 24
                    cut = (len(prefix) - gap * 12) * 2
                    extra = _add_noise(np.zeros(added), level, 99900 + number)
                    yield replace(
                        trial,
                        ident="1150-" + trial.ident,
                        cohort="long_controls",
                        last_sample=trial.last_sample + added,
                        branch_sample=len(prefix) + added,
                        pcm=pcm[:cut] + extra + pcm[cut:],
                    )


def _two_commands(ident, cohort, kind, voice, noise, gap, words, labels, seed):
    import numpy as np

    case = Case("generated", voice, "quiet", words, pause_ms=gap)
    clean = np.frombuffer(_clip(case, 0), "<i2").astype(float)
    active = np.flatnonzero(np.abs(clean) > 60)
    split = int(np.argmax(np.diff(active)))
    return Trial(
        ident,
        cohort,
        kind,
        noise,
        labels,
        int(active[-1]) + 1,
        int(active[split + 1]),
        _add_noise(clean, noise, seed),
    )


def trials():
    yield from _pairs()
    for index, (voice, noise) in enumerate(
        (("slt", 55), ("kal", 175), ("awb", 55), ("rms", 175))
    ):
        for gap in (1150, 1300, 1500):
            yield _two_commands(
                f"separate-{voice}-{gap}",
                "separate",
                "separate",
                voice,
                noise,
                gap,
                ("please show the menu", "find the calendar"),
                ("Menu", "Calendar", "Toolbar"),
                index + gap,
            )
    for i, parts in enumerate(FRESH):
        for j, gap in enumerate((1075, 1150)):
            yield _two_commands(
                f"fresh-{2 * i + j:02}",
                "fresh",
                "repair" if i < 2 else "control",
                ("awb", "kal", "rms", "slt")[(i + j) % 4],
                (55, 175)[(i + j) % 2],
                gap,
                parts,
                ("Inbox", "Reading List", "Schedule", "Contact List"),
                24416 + 2 * i + j,
            )


class _EmptyVerification:
    def verify(self, pcm, labels):
        return "", ""


def endpoint(model, trial, extended):
    stream = ReviewStream(
        model, _EmptyVerification(), consent=True, extended_pauses=extended
    )
    try:
        stream.scene(Scene(1, b"generated scene", trial.labels))
        for i in range(0, len(trial.pcm), 2400):
            stream.audio(trial.pcm[i : i + 2400].ljust(2400, b"\0"))
            # Record the endpoint before scheduling of the empty verifier can
            # shift the observation by a packet. An immediate veto also ends it.
            if stream._active_check or any(u.kind == "end" for u in stream.poll()):
                return (i // 2400 + 1) * 50
        return None
    finally:
        stream.close()


def score(trial, duration):
    if duration is None:
        return {"no_endpoint": 1}
    samples = duration * 24
    if trial.kind == "separate":
        return {
            "ended": 1,
            "crossed_second_onset": int(samples >= trial.branch_sample),
            "included_entire_second_request": int(samples >= trial.last_sample),
        }
    return {
        "ended": 1,
        "early_endpoint": int(samples < trial.last_sample),
        "before_suffix": int(
            trial.branch_sample is not None and samples < trial.branch_sample
        ),
    }


def latency(rows):
    """Packet-time overhead, with recovered incomplete prefixes kept separate."""
    from statistics import median

    values = sorted(row["delta_ms"] for row in rows if row["delta_ms"] is not None)
    if not values:
        return {"measured": 0}
    return {
        "measured": len(values),
        "delayed": sum(value > 0 for value in values),
        "median_ms": median(values),
        "p90_ms": values[(9 * len(values) - 1) // 10],
        "max_ms": max(values),
    }


def check(model):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    SetLogLevel(-2)
    engine = Model(str(model.resolve()))
    counts = {}
    rows = []
    digest = hashlib.sha256()
    for trial in trials():
        h = hashlib.sha256(trial.pcm).hexdigest()
        digest.update((trial.ident + " " + h + "\n").encode())
        base = endpoint(engine, trial, False)
        extended = endpoint(engine, trial, True)
        groups = counts.setdefault(
            trial.cohort, {"clips": 0, "current": Counter(), "extended": Counter()}
        )
        groups["clips"] += 1
        groups["current"].update(score(trial, base))
        groups["extended"].update(score(trial, extended))
        rows.append(
            {
                "id": trial.ident,
                "cohort": trial.cohort,
                "kind": trial.kind,
                "noise_rms": trial.noise,
                "pcm_sha256": h,
                "last_sound_ms": round(trial.last_sample / 24, 2),
                "suffix_onset_ms": round(trial.branch_sample / 24, 2)
                if trial.branch_sample is not None
                else None,
                "current_ms": base,
                "extended_ms": extended,
                "delta_ms": extended - base if None not in (base, extended) else None,
            }
        )
    for cohort, group in counts.items():
        positives = [
            r
            for r in rows
            if r["cohort"] == cohort and r["kind"] in ("direct", "repair")
        ]
        if positives:
            group["positive_latency"] = latency(positives)
            group["previously_complete_positive_latency"] = latency(
                [
                    r
                    for r in positives
                    if r["current_ms"] is not None
                    and r["current_ms"] >= r["last_sound_ms"]
                ]
            )
    return {
        "fixture": "review-noisy-pauses-v1",
        "synthetic": True,
        "endpoint_only": True,
        "paced": False,
        "model_sha256": model_digest(model),
        "pcm_manifest_sha256": digest.hexdigest(),
        "groups": counts,
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    print(json.dumps(check(parser.parse_args().model), indent=2))


if __name__ == "__main__":
    main()
