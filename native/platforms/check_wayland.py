"""Qualify read-only capture on a newly launched, isolated Wayland compositor."""

import argparse
import hashlib
import json
import shutil
import socket
import struct
import subprocess
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from wayland_output import (
    OUTPUT,
    SIZE,
    CaptureSession,
    PrivateOutput,
    Unavailable,
    require,
    stop_child,
    unpack_rgb,
)


def refused(operation, *args):
    try:
        operation(*args)
    except Unavailable:
        return True
    raise AssertionError("operation unexpectedly accepted")


def pattern(source):
    width, height = SIZE
    left, right = b"\x22\x6c\xad", b"\xed\x9b\x35"
    row = left * (width // 2) + right * (width // 2)

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    path = source.directory / "fixture.png"
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + row) * height))
        + chunk(b"IEND", b"")
    )
    return path, row * height


def qualify():
    require(shutil.which("swaybg"), "swaybg is required for the qualification fixture")
    for invalid in (b"P6\n1 1\n255\nxy", b"P6\n2 1\n255\nabcdef", b"not a PPM"):
        refused(unpack_rgb, invalid, (1, 1))
    with PrivateOutput.launch() as source:
        # A listener owned by this process has the same uid and wrong peer pid.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
            impostor = source.directory / "foreign.sock"
            foreign.bind(str(impostor))
            foreign.listen(1)

            def dial_impostor():
                with source.connected(impostor):
                    raise AssertionError("foreign Wayland peer accepted")

            refused(dial_impostor)
        session = CaptureSession(source)
        with patch.object(
            source, "_capture_rgb", side_effect=AssertionError("capture before consent")
        ):
            refused(session.capture)
        image, expected = pattern(source)
        with source.client(
            ["swaybg", "-o", OUTPUT, "-i", str(image), "-m", "stretch"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as painter:
            session.approve_fixture_output()
            deadline = time.monotonic() + 4
            while True:
                if painter.poll() is not None:
                    raise AssertionError(painter.stderr.read().decode(errors="replace"))
                frame = session.consume(session.capture())
                if frame.rgb == expected:
                    break
                require(
                    time.monotonic() < deadline,
                    "native scene did not match every expected pixel",
                )
                time.sleep(0.025)
            first = session.capture()
            second = session.capture()
            refused(session.consume, first)
            require(
                session.consume(second).rgb == expected,
                "latest ticket returned the wrong pixels",
            )
            refused(session.consume, second)

            ticket = session.capture()
            require(
                source.ipc(0, b"output HEADLESS-1 mode --custom 360x220")[0]["success"],
                "headless resize failed",
            )
            require(
                source.geometry()[1:] == (360, 220),
                "compositor did not report new dimensions",
            )
            refused(session.consume, ticket)
            refused(session.capture)
            session.approve_fixture_output()
            deadline = time.monotonic() + 4
            while True:
                resized = session.consume(session.capture())
                require(
                    (resized.width, resized.height) == (360, 220),
                    "wrong resized frame layout",
                )
                left = 3 * (110 * resized.width + 90)
                right = 3 * (110 * resized.width + 270)
                if (
                    resized.rgb[left : left + 3] == expected[:3]
                    and resized.rgb[right : right + 3] == expected[-3:]
                ):
                    break
                require(
                    time.monotonic() < deadline, "scene did not repaint after resize"
                )
                time.sleep(0.025)

            ticket = session.capture()
            for mode in ("320x180", "360x220"):
                result = source.ipc(
                    0, f"output HEADLESS-1 mode --custom {mode}".encode()
                )
                require(result[0]["success"], "headless mode change failed")
            refused(session.consume, ticket)
            refused(session.capture)
            session.approve_fixture_output()

            # Hold a real, completed screencopy just before the host accepts it.
            ready, release = threading.Event(), threading.Event()
            capture_native = source._capture_rgb

            def late(size):
                pixels = capture_native(size)
                ready.set()
                require(release.wait(3), "qualification gate expired")
                return pixels

            with (
                patch.object(source, "_capture_rgb", late),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                pending = pool.submit(session.capture)
                try:
                    require(ready.wait(3), "native frame did not arrive")
                    session.revoke()
                finally:
                    release.set()
                refused(pending.result)
            refused(session.capture)

            session.approve_fixture_output()
            ticket = session.capture()
            time.sleep(session.max_age + 0.02)
            refused(session.consume, ticket)
            ticket = session.capture()
            stop_child(source.child)
            refused(session.consume, ticket)
            refused(session.capture)

    return {
        "backend": "Sway headless + wlroots screencopy via grim",
        "physical_desktop": False,
        "selected_output": OUTPUT,
        "initial_dimensions": list(SIZE),
        "resized_dimensions": [resized.width, resized.height],
        "rgb_sha256": hashlib.sha256(frame.rgb).hexdigest(),
        "verified_pixels": len(expected) // 3,
        "checks": [
            "malformed and incomplete frames",
            "initial denial",
            "foreign socket peer refused",
            "pixel-exact scene",
            "superseded and consumed tickets",
            "resize invalidation and local reapproval",
            "resize and return to identical dimensions",
            "revocation during capture",
            "expired frame",
            "compositor closure",
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--approve-fixture-output",
        action="store_true",
        required=True,
        help="approve read-only capture of the new headless fixture output only",
    )
    parser.parse_args()
    try:
        print(json.dumps(qualify(), indent=2))
    except Unavailable as exc:
        parser.exit(1, f"Wayland qualification failed: {exc}\n")
