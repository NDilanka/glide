"""Replay three scripted questions through paced simulated capture and playback."""

import argparse
import hashlib
import json
import platform
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from duplex.check_session import OfflineAudio
from voice.question_mode import add_question_mode, check_question_mode

from .bench_questions import corpus, fixture, read_fixtures
from .challenge import _pcm, _resample
from .followup import confident_utterance
from .session import VoiceSession

FRAME_SECONDS = 0.05


def trial_audio(archive, rate):
    trials = [trial for trial in corpus("original") if trial.speaker == "slt"][:3]
    if archive is None:
        clips = {trial.id: fixture(trial, rate) for trial in trials}
    else:
        clips, source_rate = read_fixtures(archive, trials, None)
        if source_rate != rate:
            clips = {
                key: _pcm(
                    _resample(np.frombuffer(pcm, dtype="<i2"), source_rate, rate)
                ).tobytes()
                for key, pcm in clips.items()
            }
    return [(trial.phrase, clips[trial.id]) for trial in trials]


def replay(voice, device, pcm, expected, *, direct=False):
    target = threading.Event()
    score = {}

    def probe(primary, verifier):
        if direct:
            score["direct_exact"] = verifier == expected if verifier else None
            return
        score.update(
            primary_exact=primary.get("text") == expected,
            primary_confident=confident_utterance(primary),
            verifier_exact=verifier == expected if verifier else None,
        )

    device.rendered.clear()
    device.interrupted.clear()
    voice.arm(target, question_probe=probe)
    voice.speak("conversation_check", consent=True)

    block = device.rate // 20
    block_bytes = block * 2
    silence = bytes(block_bytes)
    frame_at = time.perf_counter() + FRAME_SECONDS
    playback_deadline = frame_at + 20
    trial_end = None
    position = 0
    yielded = False
    yield_at = followup_ms = None
    outcome = "no_followup"
    draft_exact = None
    max_callback_late = 0
    while True:
        deadline = frame_at + FRAME_SECONDS
        time.sleep(max(0, deadline - time.perf_counter()))
        now = time.perf_counter()
        max_callback_late = max(max_callback_late, now - deadline)
        if trial_end is None:
            if device.rendered.is_set():
                trial_end = now + len(pcm) / (device.rate * 2) + 6
            elif now >= playback_deadline:
                raise RuntimeError("simulated speaker did not start")

        chunk = silence
        if trial_end is not None:
            chunk = pcm[position : position + block_bytes].ljust(block_bytes, b"\0")
            position += block_bytes
        device.callback(
            chunk,
            block,
            SimpleNamespace(inputBufferAdcTime=frame_at, currentTime=now),
            False,
        )
        while not voice.events.empty():
            event = voice.events.get_nowait()
            if event.kind in {"error", "speech_error"}:
                raise RuntimeError(f"capture replay encountered {event.kind}")
            if event.target is not target:
                continue
            if event.kind in {"followup", "unheard"} and yield_at is not None:
                followup_ms = round(1000 * (time.perf_counter() - yield_at))
            if event.kind == "yield":
                yielded = True
                yield_at = time.perf_counter()
            elif event.kind == "followup":
                outcome = "exact" if event.text == expected else "mismatch"
            elif event.kind == "unheard":
                outcome = "suggested" if event.text else "unheard"
                draft_exact = event.text == expected if event.text else None

        if trial_end is not None and (
            now >= trial_end or position >= len(pcm) and outcome != "no_followup"
        ):
            break
        frame_at = max(deadline, now - FRAME_SECONDS)

    diagnostics = voice.diagnostics()
    result = {
        "yielded": yielded,
        "yield_to_decision_ms": followup_ms,
        "speaker_aborted": device.interrupted.is_set(),
        "explicit_stop": target.is_set(),
        "followup": outcome,
        "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
        "draft_exact": draft_exact,
        "stage_max_ms": {
            "generation_setup": diagnostics.max_generation_setup_ms,
            "commands": diagnostics.max_commands_ms,
            "echo_filter": diagnostics.max_echo_ms,
            "conversation": diagnostics.max_conversation_ms,
        },
        "frames": diagnostics.frames,
        "gaps": diagnostics.gaps,
        "queue_full_gaps": diagnostics.queue_full_gaps,
        "device_overflow_gaps": diagnostics.device_overflow_gaps,
        "max_worker_ms": diagnostics.max_worker_ms,
        "max_queue_wait_ms": diagnostics.max_queue_wait_ms,
        "max_simulated_callback_late_ms": round(1000 * max_callback_late, 2),
        **score,
    }
    voice.silence()
    voice.dismiss_followup()
    return result


def run(model, question_model, cross_check, clips, rate, *, direct_questions=False):
    import vosk  # Keep native modules loaded while the audio module is substituted.

    vosk.SetLogLevel(-1)
    device = OfflineAudio()
    device.rate = rate
    results = []
    with (
        patch.dict(sys.modules, {"sounddevice": device}),
        closing(
            VoiceSession(
                model,
                vocabulary="hybrid",
                diagnostics=True,
                review_questions=True,
                question_model=question_model,
                cross_check=cross_check,
                direct_questions=direct_questions,
            )
        ) as voice,
    ):
        voice.set_hands_free(True)
        voice.set_yield_on_voice(True, followups=True)
        voice.start(consent=True)
        if voice.events.get(timeout=45).kind != "ready":
            raise RuntimeError("simulated microphone did not start")
        model_id = voice.question_model_id
        for index, (expected, pcm) in enumerate(clips, 1):
            result = replay(voice, device, pcm, expected, direct=direct_questions)
            results.append({"trial": index, **result})
        voice.disable_input()
        if not voice.wait_for_input_stop(3):
            raise RuntimeError("simulated microphone did not close")
    return {
        "platform": platform.system(),
        "hardware": False,
        "synthetic": True,
        "input_rate_hz": rate,
        "question_verifier": question_model is not None,
        "cross_check": cross_check,
        "direct_questions": direct_questions,
        "question_model_id": model_id,
        "trials": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--question-model", type=Path)
    add_question_mode(parser)
    parser.add_argument("--rate", type=int, choices=(16000, 44100), default=44100)
    parser.add_argument(
        "--fixtures",
        type=Path,
        help="replay a bench_questions fixture ZIP without FFmpeg",
    )
    args = parser.parse_args()
    check_question_mode(parser, args)
    print(
        json.dumps(
            run(
                args.model,
                args.question_model,
                args.cross_check,
                trial_audio(args.fixtures, args.rate),
                args.rate,
                direct_questions=args.direct_questions,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
