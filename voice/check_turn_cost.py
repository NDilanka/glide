"""Time the first captured frame on alternating hybrid arm/disarm boundaries."""

import argparse
import importlib.util
import json
import platform
import statistics
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

from .check_hybrid import SyntheticInput
from .session import VoiceSession


def measure(session_type, model, rate):
    import vosk  # noqa: F401 - keep the native module loaded across simulated devices

    device = SyntheticInput(rate)
    session = session_type(
        model,
        vocabulary="hybrid",
        diagnostics=True,
        review_questions=True,
        echo_suppression=False,
    )
    costs = []
    samples = rate // 20
    with patch.dict(sys.modules, sounddevice=device):
        session.set_hands_free(True)
        session.start(consent=True)
        capture = session._capture
        try:
            ready = session.events.get(timeout=30)
            if ready.kind != "ready":
                raise RuntimeError(f"Microphone simulator startup failed: {ready.text}")
            for armed in (True, False) * 6:
                if armed:
                    session.arm(threading.Event())
                else:
                    session.disarm()
                time.sleep(0.062)  # Deliver a complete post-boundary block.
                device.callback(bytes(samples * 2), samples, None, False)
                deadline = time.monotonic() + 8
                while not (observation := session.diagnostics()).input_rate_hz:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Timed out waiting for the first frame.")
                    time.sleep(0.001)
                if observation.frames != 1 or observation.gaps:
                    raise RuntimeError("Expected exactly one contiguous silent frame.")
                costs.append(observation.max_worker_ms)
                time.sleep(0.10)
        finally:
            session.close()
            capture.join(10)
            if capture.is_alive():
                raise RuntimeError("Microphone simulator did not exit.")
    return {
        "first_frame_worker_ms": costs,
        "median_ms": statistics.median(costs),
        "max_ms": max(costs),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", required=True, type=Path, help="Extracted Vosk model"
    )
    parser.add_argument(
        "--rate", type=int, choices=(16000, 44100, 48000), default=44100
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Execute this trusted, compatible earlier voice/session.py for comparison.",
    )
    args = parser.parse_args()
    result = {
        "platform": platform.system(),
        "hardware": False,
        "input_rate_hz": args.rate,
        "boundaries": ["arm", "disarm"] * 6,
    }
    if args.baseline:
        name = "voice._turn_cost_baseline"
        spec = importlib.util.spec_from_file_location(name, args.baseline)
        if spec is None or spec.loader is None:
            parser.error("--baseline must point to a Python source file")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # Resolve package imports and dataclass annotations.
        try:
            spec.loader.exec_module(module)
            result["baseline"] = measure(module.VoiceSession, args.model, args.rate)
        finally:
            del sys.modules[name]
    result["current"] = measure(VoiceSession, args.model, args.rate)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
