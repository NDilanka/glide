"""Score whisper.cpp on the existing synthetic hands-free survey. CPU and WAV replay only."""

import argparse
import json
import queue
import re
import resource
import statistics
import time
import wave
from pathlib import Path

import numpy as np
from pywhispercpp.model import Model

from language.planner import CATALOG
from voice.check_hands_free import survey
from voice.session import (
    ADDRESSED_PREFIX,
    PLAN_PREFIX,
    REVISION_PREFIX,
    VoiceEvent,
    _addressed_draft,
)


class ReplayOnly:
    def __init__(self, network, threshold, detail):
        self.network = network
        self.threshold = threshold
        self.detail = detail
        self.events = queue.SimpleQueue()
        self.timings = []
        self.catalog = frozenset(
            f"{verb} {target}"
            for verb, targets in CATALOG.items()
            for target in targets
        )

    def set_hands_free(self, enabled):
        if not enabled:
            raise ValueError("Hands-free classification only")

    def arm(self, target):
        self.armed = target is not None

    def replay(self, source):
        with wave.open(source) as audio:
            assert audio.getframerate() == 16000 and audio.getnchannels() == 1
            samples = (
                np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").astype(
                    np.float32
                )
                / 32768
            )
        start = time.perf_counter()
        segments = self.network.transcribe(samples, extract_probability=True)
        duration = time.perf_counter() - start
        self.timings.append(duration)
        text = " ".join(
            re.findall(
                r"[a-z]+(?:'[a-z]+)?",
                " ".join(s.text for s in segments).lower().replace("’", "'"),
            )
        )
        confidence = min((s.probability for s in segments), default=0)
        draft = self.classify(text, confidence)
        if self.detail:
            print(
                json.dumps(
                    {
                        "text": text,
                        "confidence": confidence,
                        "duration": round(duration, 3),
                        "armed": self.armed,
                        "draft": draft,
                    }
                ),
                file=self.detail,
                flush=True,
            )

    def classify(self, text, confidence):
        draft = None
        if confidence >= self.threshold:
            if self.armed:
                draft = _addressed_draft({"text": text}, REVISION_PREFIX, self.catalog)
            else:
                command = text.removeprefix("please ")
                draft = (
                    command
                    if command in self.catalog
                    else (
                        _addressed_draft({"text": text}, ADDRESSED_PREFIX, self.catalog)
                        or _addressed_draft({"text": text}, PLAN_PREFIX, self.catalog)
                    )
                )
        if draft:
            self.events.put(
                VoiceEvent("revision" if self.armed else "dictation", draft)
            )
        return draft


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--threshold", type=float, default=0.75)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--audio-ctx", type=int, default=0)
    parser.add_argument("--detail", type=Path)
    parser.add_argument(
        "--vocabulary-hint",
        action="store_true",
        help="Provide the app and catalog names as spelling context",
    )
    parser.add_argument(
        "--timestamps", action="store_true", help="Use native Whisper time tokens"
    )
    parser.add_argument(
        "--suite", choices=("both", "survey", "holdout"), default="both"
    )
    args = parser.parse_args()
    if not args.model.is_file():
        parser.error("Expected an existing, local ggml model file")
    load_start = time.perf_counter()
    network = Model(
        str(args.model.resolve()),
        n_threads=args.threads,
        context_params={"use_gpu": False},
        language="en",
        no_context=True,
        no_timestamps=not args.timestamps,
        initial_prompt=(
            "Glide. "
            + ", ".join(
                name.title() for targets in CATALOG.values() for name in targets
            )
            + "."
        )
        if args.vocabulary_hint
        else "",
        max_tokens=26,
        greedy={"best_of": 1},
        temperature_inc=0.0,
        single_segment=True,
        print_progress=False,
        print_timestamps=False,
        print_realtime=False,
        audio_ctx=args.audio_ctx,
    )
    print(
        json.dumps(
            {
                "load_seconds": round(time.perf_counter() - load_start, 3),
                "model_bytes": args.model.stat().st_size,
                "cpu_threads": args.threads,
                "audio_ctx": args.audio_ctx,
                "threshold": args.threshold,
                "vocabulary_hint": args.vocabulary_hint,
                "timestamps": args.timestamps,
            }
        ),
        flush=True,
    )
    detail = args.detail.open("w", encoding="utf-8") if args.detail else None
    try:
        voice = ReplayOnly(network, args.threshold, detail)
        for holdout in (
            [False, True] if args.suite == "both" else [args.suite == "holdout"]
        ):
            print(json.dumps({"suite": "holdout" if holdout else "survey"}), flush=True)
            survey(voice, holdout=holdout)
        print(
            json.dumps(
                {
                    "inferences": len(voice.timings),
                    "mean_seconds": round(statistics.mean(voice.timings), 3),
                    "p95_seconds": round(float(np.percentile(voice.timings, 95)), 3),
                    "max_rss_mib": round(
                        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
                    ),
                }
            ),
            flush=True,
        )
    finally:
        if detail:
            detail.close()


if __name__ == "__main__":
    main()
