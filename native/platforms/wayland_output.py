"""Read one private headless Wayland output using wlroots screencopy via grim."""

import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

OUTPUT = "HEADLESS-1"
SIZE = (320, 180)
TIMEOUT = 4
I3_HEADER = struct.Struct("=6sII")
PPM = re.compile(rb"P6\n([0-9]{1,4}) ([0-9]{1,4})\n255\n")


class Unavailable(RuntimeError):
    pass


def require(value, message):
    if not value:
        raise Unavailable(message)


def stop_child(child):
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        require(chunk, "compositor closed its IPC connection")
        data.extend(chunk)
    return data


class PrivateOutput:
    """Own the compositor and pass verified connected sockets to capture clients."""

    def __init__(self, directory):
        self.directory = directory
        self.child = None
        self.display = None
        self.ipc_path = None
        self.monitor = None
        self.monitor_lock = threading.Lock()
        self.output_epoch = 0
        self.env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(directory),
            "XDG_RUNTIME_DIR": str(directory),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={directory}/unused-bus",
            "WLR_BACKENDS": "headless",
            "WLR_HEADLESS_OUTPUTS": "1",
            "WLR_RENDERER": "pixman",
            "WLR_LIBINPUT_NO_DEVICES": "1",
        }
        if "LD_LIBRARY_PATH" in os.environ:
            self.env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]

    @classmethod
    @contextmanager
    def launch(cls):
        for tool in ("sway", "grim"):
            require(
                shutil.which(tool),
                f"{tool} is required for the headless Wayland fixture",
            )
        with tempfile.TemporaryDirectory(prefix="glide-wl-") as name:
            source = cls(Path(name))
            config = source.directory / "sway.conf"
            config.write_text(
                "xwayland disable\nswaybg_command -\noutput HEADLESS-1 mode --custom 320x180\n"
            )
            with (source.directory / "sway.log").open("w+") as log:
                source.child = subprocess.Popen(
                    ["sway", "-c", str(config)],
                    env=source.env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                )
                try:
                    deadline = time.monotonic() + TIMEOUT
                    while time.monotonic() < deadline and source.child.poll() is None:
                        displays = list(source.directory.glob("wayland-*"))
                        displays = [path for path in displays if path.is_socket()]
                        ipc = list(
                            source.directory.glob(f"sway-ipc.*.{source.child.pid}.sock")
                        )
                        if len(displays) == len(ipc) == 1:
                            source.display, source.ipc_path = displays[0], ipc[0]
                            break
                        time.sleep(0.02)
                    if source.display is None:
                        log.seek(0)
                        raise Unavailable(
                            f"headless Wayland startup failed: {log.read()[-600:]}"
                        )
                    with source.connected(source.ipc_path) as monitor:
                        source.monitor = monitor
                        subscribed = source._request(monitor, 2, b'["output"]')
                        require(subscribed["success"], "output monitoring unavailable")
                        require(
                            source.geometry()[1:] == SIZE,
                            "unexpected initial output geometry",
                        )
                        yield source
                finally:
                    stop_child(source.child)

    @contextmanager
    def connected(self, path):
        require(
            self.child and self.child.poll() is None and path is not None,
            "private compositor closed",
        )
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(TIMEOUT)
            try:
                stream.connect(str(path))
                pid, uid, _ = struct.unpack(
                    "3i", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )
                require(
                    pid == self.child.pid and uid == os.getuid(),
                    "unexpected compositor peer",
                )
                yield stream
            except (OSError, subprocess.SubprocessError) as exc:
                raise Unavailable("private compositor connection failed") from exc

    def ipc(self, command_type, payload=b""):
        with self.connected(self.ipc_path) as stream:
            return self._request(stream, command_type, payload)

    def _request(self, stream, command_type, payload=b""):
        try:
            stream.sendall(
                I3_HEADER.pack(b"i3-ipc", len(payload), command_type) + payload
            )
            while True:
                magic, length, reply = I3_HEADER.unpack(
                    read_exact(stream, I3_HEADER.size)
                )
                require(
                    magic == b"i3-ipc" and length < 65536, "invalid compositor reply"
                )
                result = json.loads(read_exact(stream, length))
                if stream is self.monitor and reply == 0x80000001:
                    self.output_epoch += 1
                    continue
                require(reply == command_type, "unexpected compositor message")
                return result
        except OSError as exc:
            raise Unavailable("private compositor closed") from exc

    def geometry(self):
        with self.monitor_lock:
            require(self.child.poll() is None, "private compositor closed")
            outputs = self._request(self.monitor, 3)
            epoch = self.output_epoch
        require(len(outputs) == 1, "expected the single fixture output")
        output = outputs[0]
        rect = output["rect"]
        require(
            output["active"]
            and output["name"] == OUTPUT
            and output["scale"] == 1
            and output["transform"] == "normal"
            and (rect["x"], rect["y"]) == (0, 0),
            "unexpected output identity or transform",
        )
        require(
            1 <= rect["width"] <= 1024 and 1 <= rect["height"] <= 768,
            "output too large",
        )
        return (output["id"], epoch), rect["width"], rect["height"]

    @contextmanager
    def client(self, args, **kwargs):
        with self.connected(self.display) as stream:
            # libwayland consumes the already verified fd. The only display name
            # available even if a helper reopens a connection is the private path.
            fd = stream.fileno()
            env = {
                **self.env,
                "WAYLAND_SOCKET": str(fd),
                "WAYLAND_DISPLAY": str(self.display),
            }
            with subprocess.Popen(
                args, pass_fds=(fd,), env=env, stdin=subprocess.DEVNULL, **kwargs
            ) as child:
                try:
                    yield child
                finally:
                    stop_child(child)

    def _capture_rgb(self, size):
        with self.client(
            ["grim", "-o", OUTPUT, "-s", "1", "-t", "ppm", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as child:
            ppm, _ = child.communicate(timeout=TIMEOUT)
            require(child.returncode == 0, "screencopy failed")
        return unpack_rgb(ppm, size)


def unpack_rgb(ppm, size):
    header = PPM.match(ppm)
    require(
        header and tuple(map(int, header.groups())) == size, "frame dimensions changed"
    )
    pixels = ppm[header.end() :]
    require(len(pixels) == size[0] * size[1] * 3, "invalid RGB payload length")
    return pixels


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    rgb: bytes


class CaptureSession:
    """Single-use frame tickets; local consent is specific to one output layout."""

    def __init__(self, source, *, max_age=2.0):
        require(0 < max_age <= 10, "invalid frame lifetime")
        self.source = source
        self.max_age = max_age
        self.lock = threading.Lock()
        self.generation = 0
        self.layout = None
        self.latest = None

    def revoke(self):
        with self.lock:
            self.generation += 1
            self.layout = self.latest = None

    def approve_fixture_output(self):
        with self.lock:
            self.generation += 1
            self.layout = self.latest = None
            generation = self.generation
        layout = self.source.geometry()
        with self.lock:
            require(generation == self.generation, "approval revoked or superseded")
            self.layout = layout

    def capture(self):
        with self.lock:
            require(self.layout, "capture requires local approval")
            self.generation += 1
            generation = self.generation
            layout = self.layout
            self.latest = None
        started = time.monotonic()
        try:
            require(self.source.geometry() == layout, "approved output changed")
            pixels = self.source._capture_rgb(layout[1:])
            require(self.source.geometry() == layout, "output changed during capture")
            with self.lock:
                require(
                    generation == self.generation and self.layout == layout,
                    "capture revoked or superseded",
                )
                require(time.monotonic() - started <= self.max_age, "capture expired")
                ticket = object()
                self.latest = ticket, started, Frame(*layout[1:], pixels)
                return ticket
        except BaseException:
            with self.lock:
                if generation == self.generation:
                    self.layout = self.latest = None
            raise

    def consume(self, ticket):
        with self.lock:
            require(
                self.latest and self.latest[0] is ticket,
                "stale or revoked frame ticket",
            )
            _, started, frame = self.latest
            self.latest = None
            generation = self.generation
            layout = self.layout
        try:
            require(self.source.geometry() == layout, "frame output changed")
        except BaseException:
            with self.lock:
                if generation == self.generation:
                    self.layout = None
            raise
        with self.lock:
            require(
                generation == self.generation and self.layout == layout,
                "frame revoked or superseded",
            )
            require(time.monotonic() - started <= self.max_age, "frame expired")
            return frame
