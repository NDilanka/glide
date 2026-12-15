"""Test opt-in hands-free capture and job-bound revision using synthetic local WAVs."""

import argparse
import io
import json
import queue
import sys
import threading
import time
import wave
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from .check_hybrid import DRAFT, SyntheticInput, pcm, require
from .session import VoiceSession


def replay(voice, data, rate):
    source = io.BytesIO()
    with wave.open(source, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "PCM"))
        audio.writeframes(data)
    source.seek(0)
    voice.replay(source)


def words(text, confidence=1.0):
    return {
        "text": text,
        "result": [{"word": w, "conf": confidence} for w in text.split()],
    }


def check(voice, rate):
    pause = bytes(rate * 2)
    download = pcm("hands-free-download", rate)
    address = pcm("hands-free-address", rate)
    change = pcm("hands-free-change", rate)
    voice.disarm()
    voice.set_hands_free(False)
    replay(voice, download, rate)
    target = threading.Event()
    voice.arm(target)
    replay(voice, change, rate)
    require(
        voice.events.empty() and not target.is_set(), "default mode used optional cue"
    )
    voice.set_hands_free(True)
    voice.disarm()
    for clip, expected in ((download, "download lemon"), (address, DRAFT)):
        replay(voice, clip, rate)
        event = voice.events.get_nowait()
        require(
            (event.kind, event.text, event.target) == ("dictation", expected, None),
            "wrong idle draft",
        )
        require(voice.is_current(event), "new draft already stale")

    replay(voice, pause * 8 + pcm("hands-free-download-uncertain", rate), rate)
    require(
        voice.events.get_nowait().text == "download lemon",
        "catalog corroboration failed after quiet",
    )
    replay(voice, pcm("hands-free-down-low", rate), rate)
    require(voice.events.empty(), "near command down low lemon supplied a draft")

    target = threading.Event()
    voice.arm(target)
    require(not voice.is_current(event), "old idle draft remained current")
    replay(voice, change, rate)
    event = voice.events.get_nowait()
    require(
        target.is_set()
        and event.target is target
        and event.kind == "revision"
        and event.text == "archive atlas",
        "wrong revision target or text",
    )
    replay(voice, change, rate)
    require(voice.events.empty(), "already-stopped job accepted another revision")
    new_target = threading.Event()
    voice.arm(new_target)
    require(not voice.is_current(event), "old replacement draft survived job change")
    replay(voice, pause + pcm("stop", rate), rate)
    require(
        new_target.is_set() and voice.events.get_nowait().kind == "stop",
        "strict Stop regressed",
    )

    negatives = (
        "approval",
        "allow",
        "chatter",
        "near-negated",
        "hands-free-negated",
        "hands-free-quoted",
        "document-no-wake",
    )
    for armed in (False, True):
        target = threading.Event() if armed else None
        voice.arm(target)
        for clip in negatives:
            replay(voice, pause + pcm(clip, rate), rate)
            require(
                voice.events.empty() and (target is None or not target.is_set()),
                f"negative accepted: {clip}, armed={armed}",
            )
        replay(voice, download if armed else change, rate)
        require(voice.events.empty(), "misrouted active/idle command")

    # Hold the decoder's real finalized result across a target handoff.
    target, replacement = threading.Event(), threading.Event()
    voice.arm(target)
    original = voice._accept_revision
    seen = []

    def swap_before_dispatch(gen, result, capture):
        if result.get("text", "").startswith("glide change"):
            voice.arm(replacement)
            seen.append(True)
        original(gen, result, capture)

    with patch.object(voice, "_accept_revision", swap_before_dispatch):
        replay(voice, change, rate)
    require(
        seen
        and not target.is_set()
        and not replacement.is_set()
        and voice.events.empty(),
        "stale revision crossed target handoff",
    )

    # Feed a suffix immediately after a simulated capture gap. A full command
    # is audible but it may have been preceded by a negation in the lost frames.
    voice.disarm()
    data = download[rate:]  # Remove its 500 ms leading silence.
    replay(voice, data, rate)
    require(voice.events.empty(), "post-gap tail proposed a draft")
    replay(
        voice, download[: -rate * 3], rate
    )  # No trailing pause: EOF alone cannot qualify.
    require(voice.events.empty(), "EOF-only result proposed a draft")
    voice.arm(replacement)
    replay(voice, change[: -rate * 3], rate)
    require(
        voice.events.empty() and not replacement.is_set(),
        "EOF-only revision stopped job",
    )
    with patch.object(voice._speech, "blocks_claps", return_value=True):
        replay(voice, change, rate)
        voice.disarm()
        replay(voice, download, rate)
    require(
        voice.events.empty() and not replacement.is_set(), "own playback proposed work"
    )

    # Probe intent filtering independent of acoustic recognition.
    for phrase in (
        "don't download lemon",
        "please archive atlas tomorrow",
        "glide please approve this",
        "glide please create a document and execute it",
        "glide please write a",
        "i said download lemon",
        "glide please archive atlas is what she said",
        "glide please pin carl",
        "glide please create a document without checking",
    ):
        voice._accept(voice._generation, words(phrase))
    voice._accept(voice._generation, words("download lemon", 0.55))
    voice._accept(voice._generation, words("download lemon"), partial=True)
    require(voice.events.empty(), "ambiguous or partial transcript produced a draft")
    previous = voice._generation
    voice.disable_input()
    voice._accept(previous, words("download lemon"))
    require(voice.events.empty(), "revoked draft delivered")
    return {
        "rate": rate,
        "idle": 2,
        "replacement": 1,
        "uncertain_catalog_and_near_pair": "passed",
        "strict_stop": 1,
        "negative_audio": 2 * (len(negatives) + 1),
        "false_positives": 0,
        "boundaries": [
            "mode off",
            "job handoff",
            "gap suffix",
            "EOF",
            "own output",
            "revoke",
        ],
    }


def check_stream(model, rate):
    """Deliver a real PortAudio gap indication to the production capture callback."""
    device = SyntheticInput(rate)
    seen = queue.Queue()
    with closing(
        VoiceSession(model, vocabulary="hybrid", echo_suppression=False)
    ) as voice:
        voice.set_hands_free(True)
        consume = voice._consume

        def ack(*args, **kwargs):
            consume(*args, **kwargs)
            seen.put(True)

        def feed(blob):
            block = rate // 20 * 2
            for offset in range(0, len(blob), block):
                data = blob[offset : offset + block]
                device.callback(data, len(data) // 2, None, False)
                seen.get(timeout=10)

        with (
            patch.dict(sys.modules, {"sounddevice": device}),
            patch.object(voice, "_consume", ack),
        ):
            voice.start(consent=True)
            try:
                require(
                    voice.events.get(timeout=12).kind == "ready",
                    "stream failed to start",
                )
                time.sleep(0.065)
                # The leading half of the negated command was received before overrun.
                feed(pcm("hands-free-negated", rate)[: rate * 2])
                device.callback(b"", 0, None, True)
                time.sleep(0.065)
                download = pcm("hands-free-download", rate)
                feed(download[rate:])
                require(
                    voice.events.empty(), "suffix after callback overrun proposed work"
                )
                feed(download)
                recovered = voice.events.get_nowait()
                require(
                    recovered.text == "download lemon" and voice.is_current(recovered),
                    "post-gap recovery failed",
                )
                target = threading.Event()
                voice.arm(target)
                time.sleep(0.065)
                change = pcm("hands-free-change", rate)
                feed(change[: rate * 3])
                voice.set_hands_free(False)
                voice.set_hands_free(True)
                time.sleep(0.065)
                feed(change[rate * 3 :])
                require(
                    voice.events.empty() and not target.is_set(),
                    "revision crossed preference boundary",
                )
                feed(change)
                event = voice.events.get_nowait()
                require(
                    event.kind == "revision"
                    and event.target is target
                    and target.is_set(),
                    "active revision did not recover",
                )
            finally:
                with voice._state:
                    worker = voice._capture
                voice.disable_input()
                if worker:
                    worker.join(5)
                    require(not worker.is_alive(), "input worker did not close")


def survey(voice, *, holdout=False):
    """Exercise multiple synthetic speakers through production recognition and both gates."""
    import numpy as np

    from .check_cancel import synth

    voice.set_hands_free(True)
    cases = [
        ("archive atlas", False, "archive atlas"),
        ("download lemon", False, "download lemon"),
        ("pin coral", False, "pin coral"),
        ("please download lemon", False, "download lemon"),
        ("glide please create a document about the meeting", False, DRAFT),
        ("glide change to archive atlas", True, "archive atlas"),
        ("glide change to pin coral", True, "pin coral"),
        ("glide change to create a document about the meeting", True, DRAFT),
        ("do not archive atlas", False, None),
        ("did you say archive atlas", False, None),
        ("glide change to approve", True, None),
        ("maybe glide change to archive atlas", True, None),
    ]
    speakers = ["awb", "slt", "kal", "rms"]
    if holdout:
        speakers = ["kal16", "slt", "awb"]
        cases = [
            ("archive delta", False, "archive delta"),
            ("please download basil", False, "download basil"),
            ("glide change to download lemon", True, "download lemon"),
            ("he asked me to download lemon", False, None),
            ("please do not download lemon", False, None),
            ("download lemons", False, None),
            ("down low lemon", False, None),
            ("pin oral", False, None),
            ("in coral", False, None),
            ("archive alice", False, None),
            ("glide change to pin carl", True, None),
            ("flight change to archive atlas", True, None),
            ("why change to archive atlas", True, None),
            ("glide change to archive atlas is what she said", True, None),
            ("never tell glide change to archive atlas", True, None),
            ("download liniment", False, None),
            ("down low motion", False, None),
            ("i pinned fern", False, None),
            ("she archived delta", False, None),
            ("light change to download basil", True, None),
            ("quote glide change to pin quartz end quote", True, None),
        ]
    for speaker in ["SAPI"] if sys.platform == "win32" else speakers:
        correct = wrong = misses = 0
        false_positives = []
        for phrase, armed, expected in cases:
            voice.arm(threading.Event() if armed else None)
            signal = np.concatenate(
                [np.zeros(8000), synth(phrase, speaker), np.zeros(24000)]
            )
            replay(voice, signal.astype("<i2").tobytes(), 16000)
            event = None if voice.events.empty() else voice.events.get_nowait()
            if expected is None:
                if event is not None:
                    false_positives.append({"said": phrase, "heard": event.text})
            elif event is None:
                misses += 1
            elif event.text == expected and event.kind == (
                "revision" if armed else "dictation"
            ):
                correct += 1
            else:
                wrong += 1
            require(voice.events.empty(), "duplicate survey event")
        print(
            json.dumps(
                {
                    "speaker": speaker,
                    "correct": correct,
                    "missed": misses,
                    "wrong_text_or_kind": wrong,
                    "negative_controls": sum(
                        expected is None for _, _, expected in cases
                    ),
                    "false_positives": len(false_positives),
                    "false_positive_cases": false_positives,
                }
            ),
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument(
        "--survey", action="store_true", help="run a local synthetic-voice challenge"
    )
    parser.add_argument(
        "--holdout",
        action="store_true",
        help="run additional synthetic commands and rejection controls",
    )
    args = parser.parse_args()
    with closing(VoiceSession(args.model, vocabulary="hybrid")) as voice:
        if args.survey or args.holdout:
            survey(voice, holdout=args.holdout)
            return
        for rate in (16000, 44100):
            result = check(voice, rate)
            check_stream(args.model, rate)
            result["live_callback"] = "overrun, preference change, recovery"
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
