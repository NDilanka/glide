"""Replay Flite speech through local steering and report aggregate results as JSON.

Latency starts with the padded recording. Audio time counts PCM consumed by
the decoder and wall time ends when the steering update is observed. Preview
latency covers the first correct preview in successfully repaired turns.
"""

import argparse
import json
import os
from dataclasses import replace
from pathlib import Path
from statistics import median
from time import monotonic, sleep

from .local_stream import LocalStream
from .steering import Steering

_VOICES = ("slt", "awb", "rms", "kal")
_CASES = (
    ("repair", "show the menu actually the toolbar"),
    ("missing", "find the calendar"),
    ("ambiguous", "show the menu"),
    ("negated", "do not show the menu"),
)
_SAMPLE_RATE = 24000
_FRAME_MS = 50
_FRAME_BYTES = _SAMPLE_RATE * _FRAME_MS * 2 // 1000
_FRAME_SECONDS = _FRAME_MS / 1000
_FAILURES = {"error", "gap", "stopped"}
_TIMED_KINDS = ("partial", "preview", "final")


class _MeasuredStream(LocalStream):
    def __init__(self, model):
        super().__init__(model, consent=True)
        self.frames = 0
        self.audio_ms = {}

    def audio(self, pcm):
        self.frames += 1
        super().audio(pcm)

    def poll(self):
        updates = super().poll()
        for update in updates:
            if update.kind in _TIMED_KINDS and update.text:
                self.audio_ms.setdefault(update.kind, self.frames * _FRAME_MS)
        return updates


def _read_cards(tessdata):
    from PIL import ImageDraw, ImageFont

    from .stream_screen import read_scene, test_card

    initial = test_card()
    alternate = test_card(alternate=True)
    duplicate = initial.copy()
    ImageDraw.Draw(duplicate).text(
        (111, 550),
        "Menu",
        anchor="lm",
        font=ImageFont.load_default(size=36),
        fill="#202c52",
    )
    labels = {"Menu", "Toolbar", "Calendar", "Settings", "Downloads", "Messages"}
    scenes = {}
    for name, image, expected in (
        ("repair", initial, labels),
        ("missing", alternate, labels - {"Calendar"} | {"Photos"}),
        ("ambiguous", duplicate, labels - {"Menu"}),
    ):
        scene, boxes = read_scene(image, tessdata, 1)
        expected_ambiguous = ("Menu",) if name == "ambiguous" else ()
        if (
            set(scene.labels) != expected
            or tuple(boxes) != scene.labels
            or scene.ambiguous != expected_ambiguous
        ):
            return None
        scenes[name] = scene
    scenes["negated"] = scenes["repair"]
    return scenes


def _replay(steering, scene, pcm):
    steering.begin(scene, consent=True)
    ready_by = monotonic() + 5
    while not steering.ready:
        if monotonic() >= ready_by or any(e.kind in _FAILURES for e in steering.poll()):
            return False, [], {}
        sleep(0.005)

    events = []
    wall_ms = {}
    failed = False
    started = monotonic()

    def collect():
        nonlocal failed
        updates = steering.poll()
        observed = monotonic()
        for update in updates:
            if update.kind in _TIMED_KINDS and update.text:
                wall_ms.setdefault(update.kind, (observed - started) * 1000)
            if update.kind in _FAILURES or update.revision != scene.revision:
                failed = True
        events.extend(updates)

    # The first packet represents the first 50 ms of captured audio. Delayed
    # iterations continue at normal cadence instead of queueing catch-up bursts.
    due = started + _FRAME_SECONDS
    for sequence, offset in enumerate(range(0, len(pcm), _FRAME_BYTES)):
        while (remaining := due - monotonic()) > 0 and not failed:
            collect()
            sleep(min(0.005, remaining))
        chunk = pcm[offset : offset + _FRAME_BYTES].ljust(_FRAME_BYTES, b"\0")
        if failed or not steering.send(scene.revision, sequence, chunk):
            failed = True
            break
        due = monotonic() + _FRAME_SECONDS

    finish_by = monotonic() + 2
    collect()
    while not failed and not any(e.kind == "end" for e in events):
        if monotonic() >= finish_by:
            break
        sleep(0.005)
        collect()
    finished = (
        not failed
        and sum(e.kind == "speech" for e in events) == 1
        and sum(e.kind == "end" for e in events) == 1
    )
    return finished, events, wall_ms


def _latency(samples):
    if not samples:
        return {"samples": 0}
    audio, wall = zip(*samples)
    return {
        "samples": len(samples),
        "audio_p50_ms": round(median(audio)),
        "audio_max_ms": max(audio),
        "wall_p50_ms": round(median(wall)),
        "wall_max_ms": round(max(wall)),
    }


def _check(model_path, tessdata):
    stage = "dependencies"
    try:
        from vosk import Model, SetLogLevel

        stage = "model"
        if not model_path.is_dir():
            return {"passed": False, "setup_failure": stage}
        SetLogLevel(-2)
        model = Model(str(model_path))
        stage = "ocr"
        if not (tessdata / "eng.traineddata").is_file():
            return {"passed": False, "setup_failure": stage}
        scenes = _read_cards(tessdata)
        if scenes is None:
            return {"passed": False, "setup_failure": stage}
        stage = "speech_synthesis"
        from voice.test_followup import synthesize_question

        trials = [
            (name, synthesize_question(_SAMPLE_RATE, phrase, speaker))
            for speaker in _VOICES
            for name, phrase in _CASES
        ]
        if any(not pcm for _, pcm in trials):
            return {"passed": False, "setup_failure": stage}
    except Exception:  # noqa: BLE001 - Native and subprocess errors can include local paths.
        return {"passed": False, "setup_failure": stage}

    stream = None

    def factory():
        nonlocal stream
        stream = _MeasuredStream(model)
        return stream

    counts = {
        name: {"passed": 0, "trials": 0, "wrong_preview_turns": 0, "false_finals": 0}
        for name, _ in _CASES
    }
    timings = {kind: [] for kind in _TIMED_KINDS}
    incomplete = 0
    steering = Steering(factory)
    try:
        for revision, (name, pcm) in enumerate(trials, start=1):
            scene = replace(scenes[name], revision=revision)
            finished, events, wall = _replay(steering, scene, pcm)
            previews = [event.text for event in events if event.kind == "preview"]
            finals = [event.text for event in events if event.kind == "final"]
            target = steering.target
            report = counts[name]
            report["trials"] += 1
            if name == "repair":
                report["wrong_preview_turns"] += any(
                    text not in {"Menu", "Toolbar"} for text in previews
                )
                report["false_finals"] += sum(text != "Toolbar" for text in finals)
                highlights = [
                    (event.kind, event.text)
                    for event in events
                    if event.kind in ("preview", "final")
                ]
                expected = [
                    ("preview", "Menu"),
                    ("preview", "Toolbar"),
                    ("final", "Toolbar"),
                ]
                valid = (
                    highlights == expected and "partial" in wall and target == "Toolbar"
                )
            else:
                report["wrong_preview_turns"] += bool(previews)
                report["false_finals"] += len(finals)
                valid = not finals and target is None
                if name == "ambiguous":
                    valid = valid and not previews
            incomplete += not finished
            if finished and valid:
                report["passed"] += 1
            if stream is not None:
                for kind in wall.keys() & stream.audio_ms.keys():
                    if kind == "preview" and not (
                        name == "repair" and finished and valid
                    ):
                        continue
                    timings[kind].append((stream.audio_ms[kind], wall[kind]))
            steering.stop()
    finally:
        steering.close()
        closed = steering.wait_closed()

    passed = closed and all(row["passed"] == len(_VOICES) for row in counts.values())
    return {
        "passed": passed,
        "voices": len(_VOICES),
        "ocr_verified": True,
        "worker_closed": closed,
        "incomplete_trials": incomplete,
        "cases": counts,
        "latency_from_replay_start": {
            kind: _latency(data) for kind, data in timings.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    args = parser.parse_args()

    # FFmpeg and the native readers can log file names and decoded content.
    stderr = os.dup(2)
    try:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), 2)
            result = _check(args.model, args.tessdata)
    except Exception:  # noqa: BLE001 - Keep unexpected diagnostics out of the JSON harness.
        result = {"passed": False, "check_failure": "steering"}
    finally:
        os.dup2(stderr, 2)
        os.close(stderr)
    print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
