"""Offline microphone-callback, pixel OCR and streamed response check (no hardware)."""

import argparse
import json
import platform
import sys
import threading
import time
import wave
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from voice.check_hybrid import SyntheticInput

from .session import DuplexSession, LocalReview

ROOT = Path(__file__).resolve().parents[1]


def frame(label):
    image = Image.new("RGB", (680, 160), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=40)
    draw.text((18, 12), "Review queue", font=font, fill="black")
    draw.text((18, 84), label, font=font, fill="black")
    return image


class Events:
    def __init__(self, session):
        self.session = session
        self.pending = []

    def wait(self, kind, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.pending.extend(self.session.poll())
            for index, event in enumerate(self.pending):
                if event.kind == "error":
                    raise AssertionError(event.text)
                if event.kind == kind:
                    return self.pending.pop(index)
            time.sleep(0.01)
        raise AssertionError(
            f"Missing event {kind}; observed {[e.kind for e in self.pending]}"
        )


def feed(device, name):
    time.sleep(0.08)  # Capture blocks must start after the new turn's audio boundary.
    with wave.open(str(ROOT / "voice" / "fixtures" / (name + ".wav")), "rb") as source:
        assert source.getframerate() == device.rate
        while data := source.readframes(device.rate // 20):
            device.callback(data, len(data) // 2, None, False)
            time.sleep(0.05)


class HeldReview(LocalReview):
    """Keep the first response open so a real microphone revision can interrupt."""

    def __init__(self):
        self.first = True
        self.stale_entered = threading.Event()
        self.stale_released = threading.Event()

    def stream(self, draft, lines, stop):
        if draft == "hold for changed pixels":
            self.stale_entered.set()
            stop.wait(10)
            try:
                yield "Obsolete pixel result."
            finally:
                self.stale_released.set()
        elif self.first:
            self.first = False
            yield "Reading the shared view."
            stop.wait(20)
            yield "Obsolete response."
        else:
            yield from super().stream(draft, lines, stop)


class OfflineAudio(SyntheticInput):
    """PortAudio-compatible fixture source and clocked in-memory PCM sink."""

    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    def __init__(self):
        super().__init__(16000)
        self.rendered = threading.Event()
        self.interrupted = threading.Event()

    def query_devices(self, *, kind):
        if kind == "output":
            return {"default_samplerate": 16000}
        return super().query_devices(kind=kind)

    def check_output_settings(self, **kwargs):
        pass

    def RawOutputStream(
        self, *, samplerate, channels, callback, finished_callback, **kwargs
    ):
        device = self

        class Sink:
            active = False

            def __enter__(self):
                self.active = True
                self.end = threading.Event()
                self.worker = threading.Thread(target=self.play, daemon=True)
                self.worker.start()
                return self

            def play(self):
                frames = samplerate // 50
                try:
                    while not self.end.is_set():
                        data = bytearray(frames * channels * 2)
                        now = time.perf_counter()
                        timing = SimpleNamespace(
                            outputBufferDacTime=now, currentTime=now
                        )
                        callback(data, frames, timing, None)
                        if any(data):
                            device.rendered.set()
                        self.end.wait(frames / samplerate)
                except device.CallbackAbort:
                    device.interrupted.set()
                except device.CallbackStop:
                    pass
                finally:
                    finished_callback()

            def abort(self):
                device.interrupted.set()
                self.end.set()

            def __exit__(self, *_):
                self.active = False
                self.end.set()
                self.worker.join(timeout=2)

        return Sink()


def check(args):
    source = [frame("Lemon")]
    device = OfflineAudio()
    controlled = HeldReview()
    result = {"platform": platform.system(), "hardware": False}
    with (
        patch.dict(sys.modules, {"sounddevice": device}),
        closing(
            DuplexSession(args.model, args.tessdata, provider=controlled, speak=True)
        ) as session,
    ):
        events = Events(session)
        session.start_screen(lambda: source[0], 0.05)
        assert "Lemon" in events.wait("screen").text
        session.enable_microphone(consent=True)
        events.wait("ready")
        feed(device, "hands-free-download")
        assert events.wait("draft").text == "download lemon"
        events.wait("text")
        feed(device, "hands-free-change")
        prior = events.wait("cancelled")
        revision = events.wait("draft")
        assert revision.text == "archive atlas" and revision.turn > prior.turn
        events.wait("done")
        assert device.rendered.wait(10)
        feed(device, "stop")
        assert events.wait(
            "cancelled"
        ).turn == revision.turn and device.interrupted.wait(3)
        result.update(
            microphone_draft=True,
            microphone_revision=True,
            microphone_stop_during_synthesized_reply=True,
            synthetic_speaker_callback=True,
        )
        session.set_speech(False)
        session.cancel()
        feed(device, "screen-question")
        assert events.wait("draft").text == "what is on the screen"
        events.wait("done")
        result["addressed_screen_question"] = True
        session.disable_microphone()
        turn = session.submit("find lemon")
        assert events.wait("tool").tool.target == "Lemon"
        events.wait("done")
        current = events.wait("text")
        while current.turn != turn:
            current = events.wait("text")
        overlapping = session.submit("hold for changed pixels")
        assert controlled.stale_entered.wait(2)
        source[0] = frame("Atlas")
        assert events.wait("stale").turn == overlapping
        assert controlled.stale_released.wait(2)
        events.pending.extend(session.poll())
        assert not any(
            e.kind == "text" and e.turn == overlapping for e in events.pending
        )
        assert "Atlas" in events.wait("screen").text
        session.submit("find atlas")
        assert events.wait("tool").tool.target == "Atlas"
        events.wait("done")
        source[0] = None
        events.wait("stale")
        assert events.wait("screen").text == ""
        result.update(
            pixel_ocr_frames=2,
            grounded_review_cards=2,
            changed_frame_revoked=True,
            late_frame_result_discarded=True,
            missing_frame_revoked=True,
        )
    if args.gguf:
        from .realtime_gguf import GGUFReview

        provider = GGUFReview(args.planner_python, args.gguf)
        device = OfflineAudio()
        with (
            patch.dict(sys.modules, {"sounddevice": device}),
            closing(
                DuplexSession(args.model, args.tessdata, provider=provider, speak=True)
            ) as session,
        ):
            events = Events(session)
            session.start_screen(lambda: frame("Lemon"), 0.1)
            events.wait("screen")
            session.enable_microphone(consent=True)
            events.wait("ready")
            feed(device, "hands-free-download")
            assert events.wait("draft").text == "download lemon"
            events.wait("done", 120)
            assert events.wait("tool").tool.target == "Lemon"
            assert device.rendered.wait(10)
            result["gguf_spoken_draft_to_synthesized_response"] = True
            chunks = [e for e in events.pending if e.kind == "text"]
            assert len(chunks) >= 2 and chunks[-1].text.startswith(chunks[0].text)
            result["gguf_stream_text_events"] = len(chunks)
            result["gguf_grounded_review_card"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--tessdata", required=True, type=Path)
    parser.add_argument("--planner-python", type=Path)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if bool(args.gguf) != bool(args.planner_python):
        parser.error("Supply --gguf and --planner-python together.")
    data = json.dumps(check(args), indent=2) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf8")
    print(data, end="")


if __name__ == "__main__":
    main()
