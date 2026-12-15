"""Single request to the isolated Writer/Calc backend, no shell input."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lo import run_office


def main():
    # The Windows host keeps this pipe open while the operation is authorized.
    data = bytearray()
    while len(data) < 16384:
        part = os.read(0, 1)
        if not part:
            return
        if part == b"\n":
            break
        data.extend(part)
    else:
        raise ValueError("Oversize Office request")
    request = json.loads(data)
    destination = request["destination"]
    if destination is not None:
        destination = subprocess.check_output(
            ["wslpath", "-u", destination], text=True, timeout=5
        ).rstrip("\n")
    stop = threading.Event()

    def watch():
        try:
            os.read(0, 1)
        finally:
            stop.set()

    threading.Thread(target=watch, daemon=True).start()
    row = run_office(request["action"], execute=True, stop=stop, output_dir=destination)
    if "artifact" in row:
        row["artifact"] = subprocess.check_output(
            ["wslpath", "-w", row["artifact"]], text=True, timeout=5
        ).rstrip("\n")
    print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
