"""Run a local WAV-only voice qualification without opening audio devices."""

import argparse
import queue
import tempfile
import threading
import time
import wave
from array import array
from pathlib import Path
from types import SimpleNamespace

from .session import SIGNAL_DBFS, VoiceSession
from .speech import STATUS_MESSAGES, _pcm_for_device, render_status

FIXTURES = Path(__file__).resolve().with_name("fixtures")


def expect(condition, description):
    if not condition:
        raise RuntimeError(description)


def require_consent(session):
    for action in (session.start, lambda: session.speak("ready")):
        try:
            action()
        except PermissionError:
            continue
        raise RuntimeError("Audio started without explicit consent.")


def test_negative(session, fixtures):
    stop = threading.Event()
    session.arm(stop)
    for path in fixtures:
        session.replay(path)
        expect(not stop.is_set(), f"False stop from {path.name}.")
        expect(
            session.events.empty(),
            f"Unexpected command from {path.name} with a job active.",
        )
    session.disarm()
    for path in fixtures:
        session.replay(path)
        expect(session.events.empty(), f"Unexpected draft from {path.name} while idle.")


def test_draft(session, sample="dictate", expected="archive atlas"):
    session.replay(FIXTURES / "stop.wav")
    expect(session.events.empty(), "Stop while idle created an event.")
    session.replay(FIXTURES / f"{sample}.wav")
    event = session.events.get(timeout=1)
    expect(
        event.kind == "dictation" and event.text == expected,
        f"Expected an editable {expected} draft.",
    )
    expect(
        event.target is None and session.is_current(event),
        "Dictation carried job authority.",
    )
    session.arm(threading.Event())
    expect(not session.is_current(event), "Draft survived a job boundary.")
    session.replay(FIXTURES / f"{sample}.wav")
    expect(session.events.empty(), "Dictation created an event while a job was active.")
    session.disarm()


def test_stop(session, sample, *, require_partial=False):
    stop = threading.Event()
    started = threading.Event()
    completed_step = threading.Event()

    def operation():
        started.set()
        if not stop.wait(10):
            completed_step.set()

    session.arm(stop)
    task = threading.Thread(target=operation, daemon=True)
    task.start()
    expect(started.wait(2), "Test operation failed to start.")
    started_check = time.perf_counter()
    try:
        session.replay(sample)
        try:
            event = session.events.get_nowait()
        except queue.Empty as exc:
            raise RuntimeError(f"No Stop detected in {sample.name}.") from exc
        expect(
            event.kind == "stop" and event.target is stop,
            "Stop selected the wrong job.",
        )
        expect(stop.is_set(), "Stop event was not set at dispatch.")
        expect(
            not event.speech_interrupted and event.speech_started_at is None,
            "A WAV-only check incorrectly reported active playback.",
        )
        if require_partial:
            expect(
                event.partial_stop,
                f"{sample.name} did not use the stable partial path.",
            )
        task.join(1)
        expect(
            not task.is_alive() and not completed_step.is_set(),
            "Job continued after Stop.",
        )
        print(
            f"{sample.name}: active job stopped ({(time.perf_counter() - started_check) * 1000:.0f} ms WAV processing)"
        )
    finally:
        stop.set()
        session.disarm()


def test_diagnostics(session):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "silence.wav"
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "PCM"))
            audio.writeframes(b"\0" * 32000)
        session.disarm()
        session.replay(path)
        expect(
            session.diagnostics().peak_dbfs < SIGNAL_DBFS,
            "Silence appeared as microphone activity.",
        )
    session.replay(FIXTURES / "chatter.wav")
    diagnostic = session.diagnostics()
    expect(diagnostic.peak_dbfs >= SIGNAL_DBFS, "Speech produced no input level.")
    expect(
        diagnostic.matched is False, "Unrelated speech was not reported as unmatched."
    )


def test_gain():
    pcm_device = SimpleNamespace(
        query_devices=lambda **_: {"default_samplerate": 16000},
        check_output_settings=lambda **_: None,
    )
    normal, _, _ = _pcm_for_device(FIXTURES / "reply.wav", pcm_device, 0)
    reduced, _, _ = _pcm_for_device(FIXTURES / "reply.wav", pcm_device, -20)
    expect(
        len(normal) == len(reduced), "Attenuation changed the announcement duration."
    )
    ratio = max(abs(v) for v in array("h", reduced)) / max(
        abs(v) for v in array("h", normal)
    )
    expect(
        0.099 <= ratio <= 0.101,
        "The playback gain did not reduce the PCM amplitude as requested.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", required=True, type=Path, help="Extracted local Vosk model directory"
    )
    parser.add_argument(
        "--render-status",
        action="store_true",
        help="Verify local speech synthesis to WAV",
    )
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="Verify the limited alpha catalog vocabulary",
    )
    args = parser.parse_args()
    session = VoiceSession(
        args.model, vocabulary="catalog" if args.catalog else "open", diagnostics=True
    )
    require_consent(session)
    negatives = [
        "approval",
        "nearby",
        "near-flight",
        "near-stopped",
        "near-negated",
        "allow",
        "chatter",
        "reply",
    ]
    if args.catalog:
        negatives.extend(
            ("unknown-target", "flight-over-louder-reply", "nearby-over-louder-reply")
        )
    test_negative(session, [FIXTURES / f"{name}.wav" for name in negatives])
    test_draft(session)
    if args.catalog:
        test_draft(session, "dictate-pin", "pin coral")
        test_draft(session, "dictate-download", "download basil")
        test_stop(session, FIXTURES / "stop-slt.wav", require_partial=True)
        test_stop(
            session, FIXTURES / "stop-over-louder-reply.wav", require_partial=True
        )
    test_stop(session, FIXTURES / "stop.wav", require_partial=args.catalog)
    test_stop(session, FIXTURES / "stop-over-reply.wav", require_partial=args.catalog)
    test_diagnostics(session)
    test_gain()
    if args.render_status:
        with tempfile.TemporaryDirectory() as temp:
            paths = []
            for status in STATUS_MESSAGES:
                path = Path(temp) / f"{status}.wav"
                render_status(status, path)
                with wave.open(str(path), "rb") as audio:
                    expect(
                        any(audio.readframes(audio.getnframes())),
                        f"No synthesized audio for {status}.",
                    )
                paths.append(path)
            test_negative(session, paths)
    session.close()
    print(
        "PASS: local recognition, draft-only dictation, consent, and active-job Stop."
    )


if __name__ == "__main__":
    main()
