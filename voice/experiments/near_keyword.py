"""Compare endpoint-only near-match policies on shared synthetic observations."""

import argparse
import hashlib
import json
import tempfile
import wave
from contextlib import closing
from pathlib import Path

import numpy as np

from voice.challenge import _filter, _MeasuredSession, _pcm, _resample
from voice.check_barge import cancel_set, challenges, holdouts, room_variants
from voice.check_cancel import synth
from voice.echo_check import samples
from voice.session import STOP_NEAR_MATCHES
from voice.speech import render_status


def rendered_playback(holdout=False):
    # Use the exact production text and local TTS engine of the attended check.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "synthetic-check.wav"
        render_status("audio_check", path)
        with wave.open(str(path)) as stream:
            assert stream.getnchannels() == 1 and stream.getsampwidth() == 2
            raw = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
            speaker = _resample(raw, stream.getframerate(), 16000)
    # Keep four seconds of the real output waveform at the attended gain.
    speaker = _pcm(speaker[:64000] * 10 ** (-14 / 20))
    phrases = (
        "stop",
        "stop-slt",
        "cancel",
        "near-flight",
        "near-stopped",
        "near-negated",
        "nearby",
        None,
    )
    if holdout:
        phrases = (
            "glide stop",
            "glide cancel",
            "guide stop",
            "flight stop",
            "light cancel",
            "slide cancel",
            "glide stopped",
            "glide cancelled",
            "we said glide stop",
            "glide cancel the booking",
            None,
        )
    levels = (-29, -34) if holdout else (-32, -26)
    paths = (
        ((2109, 0.77), (2411, 0.19), (2810, -0.12))
        if holdout
        else ((1271, 0.65), (1613, -0.22), (1894, 0.08))
    )
    for i, level in enumerate(levels):
        for index, phrase in enumerate(phrases):
            mic = np.random.default_rng(6407 + index + i * 31 + 1024 * holdout).normal(
                0, 60, 88000
            )
            for delay, gain in paths:
                mic[delay : delay + len(speaker)] += speaker * gain
            if phrase:
                source = (
                    synth(phrase, ("rms", "kal")[i]) if holdout else samples(phrase)
                ).astype(float)
                blocks = np.array_split(source, max(1, len(source) // 800))
                loudest = max(np.mean(b**2) ** 0.5 for b in blocks)
                source *= 32768 * 10 ** (level / 20) / loudest
                start = 8701 + 81 * i
                mic[start : start + len(source)] += source
            filtered, _ = _filter(_pcm(mic), speaker, 16000, 16000)
            yield (
                f"{phrase or 'speaker-only'}/{level}",
                index < (2 if holdout else 3),
                filtered,
                16000,
            )


class NearKeywordReplay(_MeasuredSession):
    """Run the normal gate, then score counterfactual pauses without dispatch."""

    def measure(self, pcm, rate):
        self.rate = rate
        self.segment = []
        self.near_times = []
        self.keyword_times = []
        self.action_word_times = []
        return super().measure(pcm, rate)

    def _consume(self, recognizer, candidate, generation, data, *args, **kwargs):
        self.segment.append(data)
        return super()._consume(
            recognizer, candidate, generation, data, *args, **kwargs
        )

    def _accept(self, generation, result, *args, **kwargs):
        blocks, self.segment = self.segment, []
        phrase = result.get("text", "")
        words = result.get("result", [])
        if (
            self._in_frame
            and not self._trial_stop.is_set()
            and kwargs.get("endpoint", True)
            and not kwargs.get("partial", False)
            and phrase in STOP_NEAR_MATCHES
            and [w["word"] for w in words] == phrase.split()
            and all(w["conf"] >= 0.50 for w in words)
        ):
            self.near_times.append(self._elapsed_ms)
            keyword = self._spotter.stream(self.rate)
            for block in blocks:
                keyword.accept(block)
            expected = (
                "glide cancel"
                if phrase.endswith(("cancel", "cancelled"))
                else "glide stop"
            )
            if keyword.finish() and keyword.phrase == expected:
                self.keyword_times.append(self._elapsed_ms)
                if words[-1]["word"] == expected.split()[-1]:
                    self.action_word_times.append(self._elapsed_ms)
        super()._accept(generation, result, *args, **kwargs)


def run(model, spotter, suite):
    corpora = {
        "challenge": challenges,
        "rooms": room_variants,
        "cancel": cancel_set,
        "holdout": holdouts,
        "attended-prompt": rendered_playback,
        "prompt-holdout": lambda: rendered_playback(holdout=True),
    }
    totals = [0, 0]
    counts = {
        mode: [0, 0]
        for mode in (
            "default",
            "near_match",
            "keyword_confirmed_near_match",
            "keyword_and_exact_action",
        )
    }
    decisions = []
    digest = hashlib.sha256()
    with closing(
        NearKeywordReplay(model, vocabulary="catalog", spotter_model=spotter)
    ) as session:
        for name, truth, pcm, rate in corpora[suite]():
            hit = session.measure(pcm, rate)[0]
            digest.update(pcm)
            totals[truth] += 1
            counts["default"][truth] += hit
            counts["near_match"][truth] += hit or bool(session.near_times)
            counts["keyword_confirmed_near_match"][truth] += hit or bool(
                session.keyword_times
            )
            counts["keyword_and_exact_action"][truth] += hit or bool(
                session.action_word_times
            )
            if not hit and session.near_times:
                decisions.append(
                    {
                        "case": name,
                        "intended": truth,
                        "near_ms": session.near_times[0],
                        "keyword_ms": next(iter(session.keyword_times), None),
                        "action_word_ms": next(iter(session.action_word_times), None),
                    }
                )
    return {
        "suite": suite,
        "pcm_sha256": digest.hexdigest(),
        "commands": totals[1],
        "controls": totals[0],
        "outcomes": {
            mode: {"detected": c[1], "false_pauses": c[0]} for mode, c in counts.items()
        },
        "additional_candidates": decisions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path, required=True)
    parser.add_argument(
        "--suite",
        choices=(
            "challenge",
            "rooms",
            "cancel",
            "holdout",
            "attended-prompt",
            "prompt-holdout",
        ),
        required=True,
    )
    args = parser.parse_args()
    print(json.dumps(run(args.model, args.spotter_model, args.suite), indent=2))


if __name__ == "__main__":
    main()
