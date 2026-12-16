"""Exercise a question spoken over a real synthesized reply with simulated devices."""

import argparse
import importlib
import json
import platform
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from voice.check_activity import _audible_ms
from voice.check_hybrid import pcm
from voice.echo_check import samples
from voice.question_mode import add_question_mode, check_question_mode
from voice.question_verifier import is_parakeet_directory
from voice.speech import STATUS_MESSAGES

from .check_session import Events, OfflineAudio, frame
from .realtime_gguf import GGUFReview
from .session import DuplexSession, LocalReview


class StartReview:
    def __init__(self, provider):
        self.provider = provider

    def stream(self, draft, lines, stop):
        if draft == "read sample summary":
            yield STATUS_MESSAGES["conversation_check"]
        else:
            yield from self.provider.stream(draft, lines, stop)


def conversation(args, rate):
    # The mock device context restores sys.modules. Keep native bindings
    # loaded across rates so pybind types are registered only once.
    if args.spotter_model or (args.question_model and args.question_model.is_dir()):
        importlib.import_module("sherpa_onnx")
    if args.question_model and args.question_model.is_file():
        importlib.import_module("pywhispercpp.model")
    importlib.import_module("vosk")
    device = OfflineAudio()
    device.rate = rate
    data = pcm("followup-question", rate)
    onset = _audible_ms(samples("followup-question"), 16000)
    source = frame("Lemon")
    provider = (
        GGUFReview(args.planner_python, args.gguf) if args.gguf else LocalReview()
    )
    with (
        patch.dict(sys.modules, sounddevice=device),
        closing(
            DuplexSession(
                args.model,
                args.tessdata,
                provider=StartReview(provider),
                speak=True,
                spotter_model=args.spotter_model,
                question_model=args.question_model,
                cross_check=args.cross_check,
                direct_questions=args.direct_questions,
            )
        ) as session,
    ):
        session.set_yield_on_voice(True, followups=True)
        events = Events(session)
        session.start_screen(lambda: source, 0.1)
        assert "Lemon" in events.wait("screen").text
        startup = time.perf_counter()
        session.enable_microphone(consent=True)
        events.wait("ready", 35)
        startup_ms = round((time.perf_counter() - startup) * 1000)
        first = session.submit("read sample summary")
        assert events.wait("draft").turn == first
        assert events.wait("done").turn == first and device.rendered.wait(10)
        first_stop = session._stop
        time.sleep(0.20)
        start = time.perf_counter()
        block = rate // 20 * 2
        delay = None
        for i in range(0, len(data) - block + 1, block):
            wait = start + (i + block) / (rate * 2) - time.perf_counter()
            time.sleep(max(0, wait))
            if delay is None and device.interrupted.is_set():
                delay = round(1000 * (time.perf_counter() - start)) - onset
                assert not first_stop.is_set()
                assert events.wait("yield", 2).turn == first
            device.callback(data[i : i + block], block // 2, None, False)
        assert delay is not None
        reviewed = args.direct_questions and is_parakeet_directory(args.question_model)
        if reviewed:
            events.wait("unheard", 4)
            suggestion = events.wait("suggestion", 4)
            assert suggestion.text == "what is on the screen"
            assert not any(e.kind == "draft" for e in events.pending)
            # Simulate an explicit local submission after review.
            assert session.submit(suggestion.text) == first + 1
        follow = events.wait("draft", 4)
        assert follow.turn == first + 1 and follow.text == "what is on the screen"
        assert events.wait("done", 120).turn == follow.turn
        assert any(
            e.turn == follow.turn and e.kind == "text" and "Lemon" in e.text
            for e in events.pending
        )
        assert not any(e.kind in ("draft", "unheard") for e in events.pending)
        session.cancel()
        return {
            "rate": rate,
            "startup_ms": startup_ms,
            "provider": "local GGUF" if args.gguf else "literal",
            "spotter": bool(args.spotter_model),
            "question_verifier": bool(args.question_model),
            "cross_check": args.cross_check,
            "direct_questions": args.direct_questions,
            "synthesized_reply": True,
            "speaker_aborted": True,
            "onset_to_observed_abort_ms": delay,
            "poll_ms": 50,
            "stop_flag_clear_after_cutoff": True,
            "exact_unaddressed_question": True,
            "one_new_turn": True,
            **({"explicit_draft_submission": True} if reviewed else {}),
            "ocr_answer": True,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--planner-python", type=Path)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument("--question-model", type=Path)
    add_question_mode(parser)
    args = parser.parse_args()
    check_question_mode(parser, args)
    if bool(args.gguf) != bool(args.planner_python):
        parser.error("Pass --planner-python and --gguf together.")
    print(
        json.dumps(
            {
                "platform": platform.system(),
                "hardware": False,
                "trials": [conversation(args, rate) for rate in (16000, 44100)],
            },
            indent=2,
        )
    )
