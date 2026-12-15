"""Exercise idle dictation, armed Stop and capture boundaries without audio devices."""

import argparse
import io
import json
import queue
import sys
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .challenge import _pcm, _resample
from .echo_check import samples
from .session import VoiceSession

DRAFT = "create a document about the meeting"


def require(value, message):
    if not value:
        raise AssertionError(message)


def pcm(name, rate):
    return _pcm(_resample(samples(name), 16000, rate)).tobytes()


def replay(session, name, rate):
    source = io.BytesIO()
    with wave.open(source, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "PCM"))
        f.writeframes(pcm(name, rate))
    source.seek(0)
    session.replay(source)


def check_files(model, rate):
    with closing(VoiceSession(model, vocabulary="hybrid")) as voice:
        for clip in ("document-no-wake", "approval", "allow", "stop", "chatter"):
            replay(voice, clip, rate)
            require(voice.events.empty(), f"idle {clip} triggered work")
        replay(voice, "dictate-document", rate)
        draft = voice.events.get_nowait()
        require(
            draft.kind == "dictation" and draft.text == DRAFT and draft.target is None,
            "wrong draft",
        )
        for clip in (
            "near-flight",
            "near-stopped",
            "nearby",
            "near-negated",
            "approval",
            "dictate-document",
            "stop",
            "cancel",
        ):
            target = threading.Event()
            voice.arm(target)
            require(not voice.is_current(draft), "idle draft survived arming")
            replay(voice, clip, rate)
            require(
                target.is_set() == (clip in ("stop", "cancel")),
                f"wrong armed result for {clip}",
            )
            if target.is_set():
                stop = voice.events.get_nowait()
                require(
                    stop.kind == "stop"
                    and stop.target is target
                    and voice.is_current(stop),
                    "wrong target",
                )
            require(voice.events.empty(), "unexpected command or duplicate Stop")


def check_late_result(voice, rate, boundary):
    old_target, new_target = threading.Event(), threading.Event()
    armed = boundary == "replace armed job"
    voice.arm(old_target if armed else None)
    ready, release = threading.Event(), threading.Event()
    accept = voice._accept

    def held(generation, result, *args, **kwargs):
        if result.get("text") in ("glide stop", f"glide plan {DRAFT}"):
            ready.set()
            require(release.wait(5), "result barrier timed out")
        return accept(generation, result, *args, **kwargs)

    with (
        patch.object(voice, "_accept", held),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        work = pool.submit(replay, voice, "stop" if armed else "dictate-document", rate)
        try:
            require(ready.wait(10), "expected final result never arrived")
            if boundary == "revoke input":
                voice.disable_input()
            else:
                voice.arm(new_target)
        finally:
            release.set()
        work.result()
    require(
        not old_target.is_set() and not new_target.is_set() and voice.events.empty(),
        f"delayed decode escaped {boundary}",
    )


class SyntheticInput:
    """Supply blocks to the production capture callback; hardware stays closed."""

    def __init__(self, rate):
        self.rate = rate
        self.active = False
        self.callback = None

    def query_devices(self, *, kind):
        require(kind == "input", "unexpected device query")
        return {"default_samplerate": self.rate}

    def RawInputStream(self, *, callback, **kwargs):
        require(kwargs["samplerate"] == self.rate, "unexpected sample rate")
        self.callback = callback
        return self

    def __enter__(self):
        self.active = True
        return self

    def __exit__(self, *_):
        self.active = False


def check_stream(model, rate):
    device = SyntheticInput(rate)
    consumed = queue.Queue()
    modes = []
    allow_decode = threading.Event()
    allow_decode.set()
    entered = threading.Event()
    with closing(
        VoiceSession(
            model, vocabulary="hybrid", diagnostics=True, echo_suppression=False
        )
    ) as voice:
        consume, recognizer = voice._consume, voice._recognizer

        def decode(*args, **kwargs):
            entered.set()
            require(allow_decode.wait(4), "decode barrier timed out")
            consume(*args, **kwargs)
            consumed.put(args[3])

        def build(rate, *, armed):
            modes.append(armed)
            return recognizer(rate, armed=armed)

        def feed(data):
            block = rate // 20 * 2
            for pos in range(0, len(data), block):
                chunk = data[pos : pos + block]
                device.callback(chunk, len(chunk) // 2, None, False)
                require(
                    consumed.get(timeout=4) == chunk, "stale or missing audio frame"
                )

        def after_boundary():
            # A native block contains 50 ms acquired before callback delivery.
            time.sleep(0.07)

        with (
            patch.dict(sys.modules, {"sounddevice": device}),
            patch.object(voice, "_consume", decode),
            patch.object(voice, "_recognizer", build),
        ):
            try:
                try:
                    voice.start()
                except PermissionError:
                    pass
                else:
                    raise AssertionError("input opened without consent")
                voice.start(consent=True)
                require(
                    voice.events.get(timeout=10).kind == "ready",
                    "capture did not become ready",
                )
                draft = pcm("dictate-document", rate)
                silence = bytes(rate * 2)
                after_boundary()
                feed(draft + silence)
                first = voice.events.get_nowait()
                require(
                    first.kind == "dictation" and first.text == DRAFT,
                    "live draft missing",
                )
                target = threading.Event()
                voice.arm(target)
                require(
                    not voice.is_current(first), "armed session retained idle draft"
                )
                # This late callback contains pre-arm audio. Its byte marker must
                # never reach decode. The next accepted silent frame is a barrier.
                device.callback(
                    b"\1\0" * (rate // 20),
                    rate // 20,
                    SimpleNamespace(inputBufferAdcTime=1.0, currentTime=2.0),
                    False,
                )
                after_boundary()
                feed(pcm("stop", rate) + silence)
                stop = voice.events.get_nowait()
                require(
                    stop.kind == "stop" and stop.target is target and target.is_set(),
                    "stream Stop missed",
                )

                voice.disarm()
                after_boundary()
                # Split the wake phrase from its payload with a real callback
                # discontinuity. The generation and both decoder contexts expire.
                split = rate * 2  # First second contains “Glide plan”.
                feed(draft[:split])
                generation = voice._generation
                device.callback(b"", 0, None, True)
                require(
                    voice._generation != generation and voice.diagnostics().gaps == 1,
                    "gap did not invalidate",
                )
                after_boundary()
                feed(draft[split:] + silence)
                require(
                    voice.events.empty(),
                    "audio on opposite sides of gap formed a command",
                )
                feed(draft + silence)
                recovered = voice.events.get_nowait()
                require(
                    recovered.kind == "dictation" and recovered.text == DRAFT,
                    "dictation did not recover",
                )

                # Force queue overflow while a decoder is stalled; queued bytes
                # must all be discarded before the next current frame is decoded.
                allow_decode.clear()
                entered.clear()
                marker = b"\2\0" * (rate // 20)
                device.callback(marker, rate // 20, None, False)
                require(entered.wait(4), "did not enter decoder")
                for _ in range(17):
                    device.callback(marker, rate // 20, None, False)
                require(
                    voice.diagnostics().gaps >= 2 and not voice.is_current(recovered),
                    "full queue left old audio live",
                )
                allow_decode.set()
                require(
                    consumed.get(timeout=4) == marker, "stalled frame did not finish"
                )
                after_boundary()
                feed(silence)
                require(voice.events.empty(), "overflow dispatched a command")

                # Simulate a final decode already in flight during revocation.
                previous = voice._generation
                voice.disable_input()
                voice._accept(previous, {"text": "glide plan unapproved work"})
                require(voice.events.empty(), "revoked capture emitted a late draft")
                require(
                    modes == [False, True, False, False, False],
                    f"wrong decoder modes {modes}",
                )
            finally:
                allow_decode.set()
                voice.disable_input()
                with voice._state:
                    capture = voice._capture
                if capture is not None:
                    capture.join(timeout=5)
                    require(not capture.is_alive(), "capture did not close")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    for rate in (16000, 44100):
        check_files(args.model, rate)
        with closing(VoiceSession(args.model, vocabulary="hybrid")) as voice:
            for boundary in (
                "arm during dictation",
                "replace armed job",
                "revoke input",
            ):
                check_late_result(voice, rate, boundary)
        check_stream(args.model, rate)
        print(
            json.dumps(
                {
                    "rate": rate,
                    "draft": DRAFT,
                    "armed_commands": ["stop", "cancel"],
                    "file_negatives": 11,
                    "late_results_discarded": 3,
                    "stream": "consent, transitions, gap, queue overflow, revoke",
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
