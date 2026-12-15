"""Launch a command and a private Xvfb as siblings, then reap the server."""

import os
import secrets
import select
import socket
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def field(data):
    return struct.pack(">H", len(data)) + data


def run(command):
    if not command:
        raise ValueError("provide the command to run")
    with tempfile.TemporaryDirectory(prefix="glide-display-") as directory:
        cookie = secrets.token_bytes(16)
        auth = Path(directory) / "server"
        token = field(b"MIT-MAGIC-COOKIE-1") + field(cookie)
        auth.write_bytes(b"\xff\xff" + field(b"") + field(b"") + token)
        with (
            os.fdopen((pipe := os.pipe())[0], "rb") as reader,
            os.fdopen(pipe[1], "wb") as writer,
        ):
            server = subprocess.Popen(
                [
                    "Xvfb",
                    "-displayfd",
                    str(writer.fileno()),
                    "-screen",
                    "0",
                    "1280x900x24",
                    "-nolisten",
                    "tcp",
                    "-noreset",
                    "-auth",
                    str(auth),
                ],
                pass_fds=(writer.fileno(),),
            )
            writer.close()
            try:
                if not select.select([reader], [], [], 5)[0]:
                    raise RuntimeError("Xvfb startup timeout")
                number = reader.readline(12).strip()
                if not number.isdigit() or server.poll() is not None:
                    raise RuntimeError("unexpected Xvfb startup failure")
                client = Path(directory) / "client"
                client.write_bytes(
                    b"\x01\x00"
                    + field(socket.gethostname().encode())
                    + field(number)
                    + token
                )
                env = dict(
                    os.environ,
                    DISPLAY=":" + number.decode(),
                    XAUTHORITY=str(client),
                    XDG_SESSION_TYPE="x11",
                    GLIDE_XVFB_PID=str(server.pid),
                )
                env.pop("WAYLAND_DISPLAY", None)
                return subprocess.run(command, env=env, check=False).returncode
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait()


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
