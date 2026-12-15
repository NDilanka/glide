"""OS-level pixel/input path for an authenticated, sibling Xvfb and our own Chromium."""

import os
import socket
import struct
from contextlib import contextmanager
from pathlib import Path

from PIL import Image
from Xlib import X, display
from Xlib.ext import xtest


class PrivateWindow:
    def __init__(self, browser, page):
        self.conn = display.Display()
        try:
            peer = self.conn.display.socket
            pid, uid, _ = struct.unpack(
                "3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            proc = Path("/proc") / str(pid)
            if (
                peer.family != socket.AF_UNIX
                or uid != os.getuid()
                or (proc / "exe").resolve() != Path("/usr/bin/Xvfb").resolve()
                or str(pid) != os.environ.get("GLIDE_XVFB_PID")
                or int((proc / "stat").read_text().split()[3]) != os.getppid()
            ):
                raise RuntimeError(
                    "requires a private Xvfb launched by the isolated.py launcher"
                )
            if not self.conn.has_extension("XTEST"):
                raise RuntimeError("missing XTEST")
            session = browser.new_browser_cdp_session()
            processes = session.send("SystemInfo.getProcessInfo")["processInfo"]
            session.detach()
            (self.pid,) = [p["id"] for p in processes if p["type"] == "browser"]
            self.root = self.conn.screen().root
            self.pid_atom = self.conn.intern_atom("_NET_WM_PID")
            self.window = self.conn.get_input_focus().focus
            self.origin = None
            # Calibrate a blank page before navigation. No benchmark data are available yet.
            page.set_content("<style>html {background:rgb(71,144,211)}</style>")
            page.wait_for_function(
                "innerWidth===900 && innerHeight===600", timeout=2000
            )
            page.evaluate(
                "new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))"
            )
            if self.pixels() != bytes((71, 144, 211)) * (900 * 600):
                raise RuntimeError("X11 viewport calibration failed")
        except BaseException:
            self.conn.close()
            raise

    @contextmanager
    def validated(self):
        self.conn.grab_server()
        try:
            windows = [
                w
                for w in self.root.query_tree().children
                if w.get_attributes().map_state == X.IsViewable
            ]
            if (
                windows != [self.window]
                or self.conn.get_input_focus().focus != self.window
            ):
                raise RuntimeError("unexpected window or focus")
            pid = self.window.get_full_property(self.pid_atom, X.AnyPropertyType)
            if pid is None or list(pid.value) != [self.pid]:
                raise RuntimeError("browser identity changed")
            g = self.window.get_geometry()
            root = self.root.get_geometry()
            if (
                (g.width, g.height, g.depth, g.border_width) != (900, 687, 24, 0)
                or g.x < 0
                or g.y < 0
                or g.x + 900 > root.width
                or g.y + 687 > root.height
            ):
                raise RuntimeError("unsupported browser window geometry")
            origin = (g.x, g.y + 87)
            if self.origin is not None and self.origin != origin:
                raise RuntimeError("browser moved")
            self.origin = origin
            yield
        finally:
            self.conn.ungrab_server()
            self.conn.sync()

    def pixels(self):
        with self.validated():
            raw = self.window.get_image(0, 87, 900, 600, X.ZPixmap, 0xFFFFFFFF).data
        return Image.frombytes("RGB", (900, 600), raw, "raw", "BGRX").tobytes()

    def click(self, x, y):
        if not (0 <= x < 900 and 0 <= y < 600):
            raise ValueError("outside viewport")
        with self.validated():
            ox, oy = self.origin
            xtest.fake_input(
                self.conn, X.MotionNotify, x=ox + x, y=oy + y, root=self.root
            )
            xtest.fake_input(self.conn, X.ButtonPress, 1)
            xtest.fake_input(self.conn, X.ButtonRelease, 1)

    def close(self):
        self.conn.close()
