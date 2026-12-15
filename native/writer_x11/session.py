"""A new cookie-authenticated, Unix-only Xvfb server and its private Writer."""

import ctypes as c
import os
import secrets
import select
import socket
import struct
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qualify_x11 import Display, Event, Id, Int, PId, PInt, PUnsigned, Unsigned, bind, load_x11

PTR = c.c_void_p


class Refused(RuntimeError):
    pass


def stop_child(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


class PrivateDisplay:
    def __init__(self, server, name, env):
        self.server, self.env = server, env
        self.x = x = load_x11()
        bind(x, [
            ("XQueryTree", Int, Display, Id, PId, PId, c.POINTER(PId), PUnsigned),
            ("XGetWindowProperty", Int, Display, Id, Id, c.c_long, c.c_long, Int, Id, PId,
             PInt, PId, PId, c.POINTER(PTR)),
            ("XFree", Int, PTR), ("XGrabServer", Int, Display), ("XUngrabServer", Int, Display),
        ])
        self.xt = c.CDLL("libXtst.so.6")
        bind(self.xt, [("XTestFakeKeyEvent", Int, Display, Unsigned, Int, Id)])
        old = os.environ.get("XAUTHORITY")
        try:
            os.environ["XAUTHORITY"] = env["XAUTHORITY"]
            self.d = x.XOpenDisplay(name.encode("ascii"))
        finally:
            if old is None:
                del os.environ["XAUTHORITY"]
            else:
                os.environ["XAUTHORITY"] = old
        if not self.d:
            raise Refused("Cannot connect to the new private Xvfb")
        with socket.socket(fileno=os.dup(x.XConnectionNumber(self.d))) as sock:
            peer, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if sock.family != socket.AF_UNIX or peer != server.pid or uid != os.getuid():
                x.XCloseDisplay(self.d)
                raise Refused("X server peer differs from the child process")
        self.root = x.XDefaultRootWindow(self.d)
        self.atoms = {s: x.XInternAtom(self.d, s.encode(), 0) for s in ("_NET_WM_PID", "WM_NAME", "_NET_WM_NAME")}

    def children(self):
        root, parent, items, count = Id(), Id(), PId(), Unsigned()
        if not self.x.XQueryTree(self.d, self.root, c.byref(root), c.byref(parent), c.byref(items), c.byref(count)):
            raise Refused("Cannot inspect private display")
        try:
            return list(items[:count.value]) if items else []
        finally:
            if items:
                self.x.XFree(items)

    def prop(self, window, name):
        typ, fmt, size, after, ptr = Id(), Int(), Id(), Id(), PTR()
        code = self.x.XGetWindowProperty(self.d, window, self.atoms[name], 0, 255, 0, 0,
                                         c.byref(typ), c.byref(fmt), c.byref(size), c.byref(after), c.byref(ptr))
        try:
            if code or not ptr or not size.value or after.value:
                return None
            if name == "_NET_WM_PID" and fmt.value == 32 and size.value == 1:
                return c.cast(ptr, PId)[0]
            if fmt.value == 8:
                return c.string_at(ptr, size.value).decode("utf-8", "replace")
        finally:
            if ptr:
                self.x.XFree(ptr)

    def title(self, w):
        return self.prop(w, "_NET_WM_NAME") or self.prop(w, "WM_NAME") or ""

    def focus(self, w):
        self.x.XSetInputFocus(self.d, w, 0, 0)
        self.x.XSync(self.d, 0)

    def focused(self):
        w, revert = Id(), Int()
        self.x.XGetInputFocus(self.d, c.byref(w), c.byref(revert))
        return w.value

    def focus_lost(self):
        lost = False
        while self.x.XPending(self.d):
            event = Event()
            self.x.XNextEvent(self.d, c.byref(event))
            lost |= event.type == 10
        return lost

    def chord(self, symbols):
        codes = [self.x.XKeysymToKeycode(self.d, value) for value in symbols]
        if not all(codes):
            raise Refused("Key unavailable in the private keyboard map")
        for down, sequence in [(1, codes), (0, reversed(codes))]:
            for key in sequence:
                if not self.xt.XTestFakeKeyEvent(self.d, key, down, 0):
                    raise Refused("XTEST refused a private-display key")


@contextmanager
def private_display(path):
    auth = path / "Xauthority"
    fields = [b"", b"", b"MIT-MAGIC-COOKIE-1", secrets.token_bytes(16)]
    auth.write_bytes(b"\xff\xff" + b"".join(struct.pack("!H", len(f)) + f for f in fields))
    auth.chmod(0o600)
    rd, wr = os.pipe()
    server = None
    display = None
    try:
        server = subprocess.Popen(["Xvfb", "-displayfd", str(wr), "-screen", "0", "1024x768x24",
                                   "-auth", str(auth), "-nolisten", "tcp", "-noreset"], pass_fds=(wr,), start_new_session=True)
        os.close(wr)
        wr = None
        if not select.select([rd], [], [], 5)[0]:
            raise Refused("Private Xvfb startup timed out")
        number = os.read(rd, 32).strip()
        if not number.isdigit():
            raise Refused("Xvfb did not allocate a display")
        name = ":" + number.decode("ascii")
        # Drop host desktop, config, accessibility bus and profile variables.
        env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": str(path),
               "XDG_RUNTIME_DIR": str(path), "TMPDIR": str(path), "DISPLAY": name,
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(path / "no-bus"),
               "SAL_USE_VCLPLUGIN": "gen", "SAL_DISABLE_OPENCL": "1", "XAUTHORITY": str(auth)}
        display = PrivateDisplay(server, name, env)
        yield display
    finally:
        if display:
            display.x.XCloseDisplay(display.d)
        stop_child(server)
        os.close(rd)
        if wr is not None:
            os.close(wr)


@contextmanager
def writer(display, document):
    profile = document.parent / "profile"
    user = profile / "user"
    user.mkdir(parents=True)
    (user / "registrymodifications.xcu").write_text(
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" '
        'oor:op="fuse"><value>false</value></prop></item></oor:items>')
    exe = Path("/usr/lib/libreoffice/program/soffice.bin")
    if not exe.is_file():
        raise Refused("Install the distribution LibreOffice Writer package")
    args = [str(exe), "-env:UserInstallation=" + profile.as_uri(), "--norestore",
            "--nologo", "--nofirststartwizard", str(document)]
    process = None
    try:
        for _ in range(3):
            process = subprocess.Popen(args, env=display.env, cwd=document.parent, stdout=subprocess.DEVNULL,
                                       start_new_session=True)
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and process.poll() is None:
                for w in display.children():
                    if (display.prop(w, "_NET_WM_PID") == process.pid and
                            document.name in display.title(w) and "Writer" in display.title(w)):
                        display.focus(w)
                        display.x.XSelectInput(display.d, w, 1 << 21)
                        display.x.XSync(display.d, 0)
                        yield process, w
                        return
                time.sleep(.05)
            if process.poll() != 81:  # LibreOffice can request a first-profile restart.
                break
        raise Refused("No Writer window for the new document and spawned process")
    finally:
        stop_child(process)
