"""Score the whole command gate on generated commands and similar phrases."""

import argparse
import subprocess
import threading
from pathlib import Path

from .echo_check import wav
from .session import VoiceSession


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--spotter-model", type=Path)
    parser.add_argument("--sensitive-stop", action="store_true")
    args = parser.parse_args()
    session = VoiceSession(
        args.model,
        vocabulary="catalog",
        spotter_model=args.spotter_model,
        sensitive_stop=args.sensitive_stop,
    )
    totals = {"stop": 0, "cancel": 0, "control": 0}
    hits = totals.copy()
    groups = {
        "stop": ["glide stop"],
        "cancel": ["glide cancel"],
        "control": [
            "light stop",
            "flight stop",
            "glide stock",
            "glide stopped",
            "glide start",
            "glide shop",
            "slide stop",
            "guide stop",
            "glide top",
            "glide stop now",
            "do not say glide stop",
            "light cancel",
            "flight cancel",
            "glide cancelled",
            "glide cancel now",
        ],
    }
    try:
        for group, phrases in groups.items():
            for phrase in phrases:
                for voice in ("slt", "rms", "awb", "kal"):
                    data = subprocess.check_output(
                        [
                            "ffmpeg",
                            "-nostdin",
                            "-v",
                            "error",
                            "-f",
                            "lavfi",
                            "-i",
                            f"flite=voice={voice}:text={phrase}",
                            "-af",
                            "adelay=150,apad=pad_dur=1.15",
                            "-ar",
                            "16000",
                            "-ac",
                            "1",
                            "-f",
                            "s16le",
                            "-",
                        ]
                    )
                    event = threading.Event()
                    session.arm(event)
                    session.replay(wav(data))
                    triggered = event.is_set()
                    if triggered:
                        assert session.events.get_nowait().target is event
                    if triggered != (group != "control"):
                        print("False Stop" if triggered else "Miss", voice, phrase)
                    totals[group] += 1
                    hits[group] += triggered
    finally:
        session.close()
    for group, total in totals.items():
        print(f"{group} triggers {hits[group]}/{total}")


if __name__ == "__main__":
    main()
