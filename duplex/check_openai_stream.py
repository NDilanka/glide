"""Exercise a loopback Realtime socket, or explicitly send a synthetic hosted turn."""

import argparse
import base64
import io
import json
import os
import queue
import threading
import time
import wave
from contextlib import closing, contextmanager
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .openai_stream import MAX_PACKET, PCM_BYTES, OpenAIStream, openai_stream
from .stream_types import Scene


def synthetic_scene(labels=("ORCHID 73",)):
    image = Image.new("RGB", (480, 140), "white")
    ImageDraw.Draw(image).text(
        (30, 25), "ORCHID 73", fill="black", font=ImageFont.load_default(size=52)
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return Scene(1, buffer.getvalue(), labels)


@contextmanager
def loopback():
    from websockets.sync.client import connect
    from websockets.sync.server import serve

    peer = queue.Queue(1)
    released = threading.Event()

    def handler(ws):
        peer.put(ws)
        released.wait(15)

    with serve(handler, "127.0.0.1", 0, close_timeout=0.2) as server:
        port = server.socket.getsockname()[1]
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def connect_local():
            return connect(
                f"ws://127.0.0.1:{port}",
                proxy=None,
                open_timeout=2,
                close_timeout=0.2,
                max_size=MAX_PACKET,
            )

        try:
            yield connect_local, peer
        finally:
            released.set()
            server.shutdown()
            worker.join(1)


def emit(ws, kind, **fields):
    ws.send(json.dumps({"type": kind, **fields}))


def receive(ws, kind):
    event = json.loads(ws.recv(timeout=3))
    if event["type"] != kind:
        raise AssertionError("Unexpected wire event type.")
    return event


def configure(ws):
    emit(ws, "session.created", session={"type": "realtime"})
    settings = receive(ws, "session.update")["session"]
    assert settings["output_modalities"] == ["text"] and settings["tools"] == []
    assert settings["tool_choice"] == "none"
    assert settings["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert settings["audio"]["input"]["turn_detection"] == {
        "type": "semantic_vad",
        "eagerness": "auto",
        "create_response": False,
        "interrupt_response": False,
    }
    emit(ws, "session.updated", session=settings)


def wait_update(provider, kind):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        for update in provider.poll():
            if update.kind == kind:
                return update
            if update.kind == "error":
                raise AssertionError("Stream reported an error.")
        time.sleep(0.005)
    raise AssertionError(f"Missing {kind} update.")


def stop_turn(ws, item):
    emit(ws, "input_audio_buffer.speech_stopped", item_id=item)
    emit(ws, "input_audio_buffer.committed", item_id=item)
    return receive(ws, "response.create")["response"]["metadata"]


def finish(ws, response_id, text):
    emit(ws, "response.output_text.delta", response_id=response_id, delta=text)
    emit(ws, "response.output_text.done", response_id=response_id, text=text)
    emit(ws, "response.done", response={"id": response_id, "status": "completed"})


def scripted():
    with (
        loopback() as (connector, peer),
        closing(OpenAIStream(connector, consent=True)) as provider,
    ):
        ws = peer.get(timeout=3)
        scene = synthetic_scene()
        pcm = bytes(range(120)) * 20
        provider.scene(scene)
        provider.audio(pcm)
        configure(ws)
        parts = receive(ws, "conversation.item.create")["item"]["content"]
        assert base64.b64decode(parts[1]["image_url"].split(",")[1]) == scene.png
        assert (
            base64.b64decode(receive(ws, "input_audio_buffer.append")["audio"]) == pcm
        )
        emit(ws, "input_audio_buffer.speech_started", item_id="first")
        wait_update(provider, "speech")
        first = stop_turn(ws, "first")
        emit(ws, "response.created", response={"id": "r1", "metadata": first})
        emit(
            ws,
            "response.output_text.delta",
            response_id="r1",
            delta="HIGHLIGHT ORCHID 73",
        )
        assert wait_update(provider, "preview").text == "ORCHID 73"
        provider.audio(pcm)
        assert (
            base64.b64decode(receive(ws, "input_audio_buffer.append")["audio"]) == pcm
        )
        emit(ws, "input_audio_buffer.speech_started", item_id="second")
        assert receive(ws, "response.cancel")["response_id"] == "r1"
        emit(
            ws,
            "response.output_text.done",
            response_id="r1",
            text="HIGHLIGHT ORCHID 73",
        )
        emit(ws, "response.done", response={"id": "r1", "status": "completed"})
        second = stop_turn(ws, "second")
        emit(ws, "response.created", response={"id": "r2", "metadata": second})
        finish(ws, "r2", "HIGHLIGHT ORCHID 73")
        assert wait_update(provider, "final").text == "ORCHID 73"
        return {
            "transport": "loopback WebSocket",
            "pcm_verified": True,
            "png_verified": True,
            "pcm_while_answering": True,
            "barge_in_cancel": True,
            "grounded_final": True,
            "passed": True,
        }


def hosted():
    import numpy as np

    key = os.environ.get("GLIDE_OPENAI_API_KEY")
    if not key:
        raise SystemExit("Set GLIDE_OPENAI_API_KEY for the hosted synthetic check.")
    path = (
        Path(__file__).resolve().parents[1]
        / "voice"
        / "fixtures"
        / "followup-question.wav"
    )
    with wave.open(str(path), "rb") as source:
        assert source.getsampwidth() == 2 and source.getnchannels() == 1
        samples = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
        positions = np.arange(0, len(samples), source.getframerate() / 24000)
        pcm = (
            np.interp(positions, np.arange(len(samples)), samples)
            .astype("<i2")
            .tobytes()
        )
    observed = set()
    start = time.monotonic()
    passed = False
    with closing(openai_stream(key, consent=True)) as provider:
        # Empty OCR list ensures the codeword can only come from the synthetic pixels.
        provider.scene(synthetic_scene(labels=()))
        offset = 0
        while time.monotonic() - start < 30:
            # Continue sending room silence through VAD endpointing and inference.
            chunk = pcm[offset : offset + PCM_BYTES].ljust(PCM_BYTES, b"\x00")
            provider.audio(chunk)
            offset += PCM_BYTES
            terminal = False
            for update in provider.poll():
                observed.add(update.kind)
                if update.kind in ("answer", "final", "error"):
                    passed = "orchid" in update.text.casefold() and "73" in update.text
                    terminal = True
            if terminal:
                break
            time.sleep(0.05)
    return {
        "transport": "OpenAI Realtime",
        "model": "gpt-realtime-2.1",
        "synthetic_audio": True,
        "synthetic_image": True,
        "speech_detected": "speech" in observed,
        "endpoint_detected": "end" in observed,
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "passed": passed and {"speech", "end"}.issubset(observed),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hosted-synthetic",
        action="store_true",
        help="Send a generated PNG and bundled synthetic speech to OpenAI (billable).",
    )
    args = parser.parse_args()
    try:
        result = hosted() if args.hosted_synthetic else scripted()
    except Exception as exc:  # noqa: BLE001 - never expose source data or credentials
        raise SystemExit("Stream check failed (" + type(exc).__name__ + ").") from None
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
