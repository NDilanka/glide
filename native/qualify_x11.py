#!/usr/bin/env python3
"""Qualify X11 capture and local events on one disposable window."""

import argparse
import ctypes as c
import hashlib
import json
import os
import re
import select
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

DISPLAY_NAME = re.compile(r"(?:unix)?(:\d+)(?:\.\d+)?")
ACTIVE_OUTPUT = re.compile(
    r"^(\S+) connected (?:primary )?(\d+)x(\d+)([+-]\d+)([+-]\d+)\b"
)
HARDWARE_CONNECTOR = re.compile(
    r"(?:DP|DVI-[ADI]|DSI|eDP|HDMI-[AB]|LVDS|USB|VGA)-\d+(?:-\d+)*"
)
VIRTUAL_DRIVERS = {
    "bochs",
    "evdi",
    "hyperv_drm",
    "qxl",
    "vboxvideo",
    "virtio_gpu",
    "vkms",
    "vmwgfx",
}

WINDOW_SIZE = (540, 226)
ARM = (24, 148, 174, 42)
STOP = (218, 148, 174, 42)
PATCHES = ((26, 96, 42, 26), (68, 96, 42, 26))
STEPS = ("takeover", "stop", "focus-loss", "close")
ARMED_MESSAGES = {
    "takeover": "Armed. Click either color swatch to take over.",
    "stop": "Armed. Press Escape or click Stop.",
    "focus-loss": "Armed. Switch to another window using your desktop.",
}

KEY_PRESS, BUTTON_PRESS, FOCUS_OUT, EXPOSE = 2, 4, 10, 12
DESTROY_NOTIFY, UNMAP_NOTIFY, CLIENT_MESSAGE = 17, 18, 33
KEY_PRESS_MASK, BUTTON_PRESS_MASK = 1 << 0, 1 << 2
EXPOSURE_MASK, STRUCTURE_NOTIFY_MASK, FOCUS_CHANGE_MASK = 1 << 15, 1 << 17, 1 << 21
NOTIFY_GRAB, NOTIFY_UNGRAB, NOTIFY_INFERIOR = 1, 2, 2


class ProbeError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise ProbeError(message)


def command(*args):
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    require(result.returncode == 0, f"{args[0]} could not confirm the local desktop")
    return result.stdout


def server_process(fd):
    # Duplicate the descriptor so closing this object leaves Xlib's connection open.
    with socket.socket(fileno=os.dup(fd)) as connection:
        require(
            connection.family == socket.AF_UNIX,
            "X11 connection must use a local Unix socket",
        )
        credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    pid, _, _ = struct.unpack("3i", credentials)
    require(pid > 0, "cannot identify the local X server")
    return Path(f"/proc/{pid}/comm").read_text().strip()


def verify_session(display_number):
    session_type = os.environ.get("XDG_SESSION_TYPE")
    require(
        session_type in (None, "x11"), "the current environment is not an X11 desktop"
    )
    session_id = os.environ.get("XDG_SESSION_ID") or "auto"
    result = command(
        "loginctl",
        "show-session",
        "--no-pager",
        "--property=Type,Active,Remote,Seat,User,Display",
        "--",
        session_id,
    )
    session = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
    require(
        session.get("Type") == "x11"
        and session.get("Active") == "yes"
        and session.get("Remote") == "no"
        and session.get("Seat")
        and session.get("User") == str(os.getuid()),
        "the current user needs an active, local logind X11 seat",
    )
    session_display = session.get("Display", "")
    if session_display:
        match = DISPLAY_NAME.fullmatch(session_display)
        require(
            match and match[1] == display_number,
            "DISPLAY is outside the active X11 seat",
        )


def physical_outputs():
    """Conservatively match an active RandR output to an enabled DRM connector."""
    connectors = set()
    for connector in Path("/sys/class/drm").glob("card*-*"):
        card, name = connector.name.split("-", 1)
        if not HARDWARE_CONNECTOR.fullmatch(name):
            continue
        try:
            if (connector / "status").read_text().strip() != "connected":
                continue
            if (connector / "enabled").read_text().strip() != "enabled":
                continue
            driver = connector.parent / card / "device/driver"
            driver_name = driver.resolve(strict=True).name
        except (FileNotFoundError, PermissionError):
            continue
        if driver_name in VIRTUAL_DRIVERS:
            continue
        connectors.add(name)

    outputs = {}
    for line in command("xrandr", "--current").splitlines():
        match = ACTIVE_OUTPUT.match(line)
        if match and match[1] in connectors:
            width, height, x, y = map(int, match.groups()[1:])
            outputs[match[1]] = (x, y, width, height)
    require(
        outputs, "no active RandR output matches an enabled, connected DRM connector"
    )
    return outputs


Display = c.c_void_p
Id = c.c_ulong
Int, Unsigned = c.c_int, c.c_uint
PInt, PUnsigned, PId = c.POINTER(Int), c.POINTER(Unsigned), c.POINTER(Id)

ANY = [("type", Int), ("serial", Id), ("send_event", Int), ("display", Display)]
ON_WINDOW = ANY + [("window", Id)]


class InputEvent(c.Structure):
    # XButtonEvent and XKeyEvent have the same layout. detail stores the button/keycode.
    _fields_ = ON_WINDOW + [
        ("root", Id),
        ("subwindow", Id),
        ("time", Id),
        ("x", Int),
        ("y", Int),
        ("x_root", Int),
        ("y_root", Int),
        ("state", Unsigned),
        ("detail", Unsigned),
        ("same_screen", Int),
    ]


class FocusEvent(c.Structure):
    _fields_ = ON_WINDOW + [("mode", Int), ("detail", Int)]


class ClientMessage(c.Structure):
    # Xlib stores format-32 ClientMessage data in the native long array.
    _fields_ = ON_WINDOW + [
        ("message_type", Id),
        ("format", Int),
        ("data", c.c_long * 5),
    ]


class WindowChange(c.Structure):
    _fields_ = ANY + [("event", Id), ("window", Id)]


class Event(c.Union):
    _fields_ = [
        ("type", Int),
        ("input", InputEvent),
        ("focus", FocusEvent),
        ("client", ClientMessage),
        ("change", WindowChange),
        ("pad", c.c_long * 24),
    ]


class XError(c.Structure):
    _fields_ = [
        ("type", Int),
        ("display", Display),
        ("resourceid", Id),
        ("serial", Id),
        ("error_code", c.c_ubyte),
        ("request_code", c.c_ubyte),
        ("minor_code", c.c_ubyte),
    ]


class Color(c.Structure):
    _fields_ = [
        ("pixel", Id),
        ("red", c.c_ushort),
        ("green", c.c_ushort),
        ("blue", c.c_ushort),
        ("flags", c.c_char),
        ("pad", c.c_char),
    ]


ErrorHandler = c.CFUNCTYPE(Int, Display, c.POINTER(XError))


def bind(library, signatures):
    for name, result, *args in signatures:
        function = getattr(library, name)
        function.restype = result
        function.argtypes = args


def load_x11():
    x = c.CDLL("libX11.so.6")
    bind(
        x,
        [
            ("XOpenDisplay", Display, c.c_char_p),
            ("XCloseDisplay", Int, Display),
            ("XConnectionNumber", Int, Display),
            ("XSetErrorHandler", c.c_void_p, ErrorHandler),
            ("XDefaultRootWindow", Id, Display),
            ("XDefaultScreen", Int, Display),
            ("XDefaultColormap", Id, Display, Int),
            ("XBlackPixel", Id, Display, Int),
            ("XWhitePixel", Id, Display, Int),
            (
                "XCreateSimpleWindow",
                Id,
                Display,
                Id,
                Int,
                Int,
                Unsigned,
                Unsigned,
                Unsigned,
                Id,
                Id,
            ),
            ("XCreateGC", c.c_void_p, Display, Id, Id, c.c_void_p),
            ("XStoreName", Int, Display, Id, c.c_char_p),
            ("XInternAtom", Id, Display, c.c_char_p, Int),
            ("XSetWMProtocols", Int, Display, Id, PId, Int),
            ("XSelectInput", Int, Display, Id, c.c_long),
            ("XMapWindow", Int, Display, Id),
            ("XMoveWindow", Int, Display, Id, Int, Int),
            ("XDestroyWindow", Int, Display, Id),
            (
                "XAllocNamedColor",
                Int,
                Display,
                Id,
                c.c_char_p,
                c.POINTER(Color),
                c.POINTER(Color),
            ),
            ("XSetForeground", Int, Display, c.c_void_p, Id),
            (
                "XFillRectangle",
                Int,
                Display,
                Id,
                c.c_void_p,
                Int,
                Int,
                Unsigned,
                Unsigned,
            ),
            ("XDrawString", Int, Display, Id, c.c_void_p, Int, Int, c.c_char_p, Int),
            (
                "XGetImage",
                c.c_void_p,
                Display,
                Id,
                Int,
                Int,
                Unsigned,
                Unsigned,
                Id,
                Int,
            ),
            ("XGetPixel", Id, c.c_void_p, Int, Int),
            ("XDestroyImage", Int, c.c_void_p),
            ("XFreePixmap", Int, Display, Id),
            (
                "XGetGeometry",
                Int,
                Display,
                Id,
                PId,
                PInt,
                PInt,
                PUnsigned,
                PUnsigned,
                PUnsigned,
                PUnsigned,
            ),
            ("XTranslateCoordinates", Int, Display, Id, Id, Int, Int, PInt, PInt, PId),
            ("XGetInputFocus", Int, Display, PId, PInt),
            ("XSetInputFocus", Int, Display, Id, Int, Id),
            ("XLookupKeysym", Id, c.POINTER(InputEvent), Int),
            ("XKeysymToKeycode", c.c_ubyte, Display, Id),
            ("XSync", Int, Display, Int),
            ("XPending", Int, Display),
            ("XNextEvent", Int, Display, c.POINTER(Event)),
            ("XPutBackEvent", Int, Display, c.POINTER(Event)),
        ],
    )
    return x


def load_composite():
    composite = c.CDLL("libXcomposite.so.1")
    bind(
        composite,
        [
            ("XCompositeQueryExtension", Int, Display, PInt, PInt),
            ("XCompositeQueryVersion", Int, Display, PInt, PInt),
            ("XCompositeRedirectWindow", None, Display, Id, Int),
            ("XCompositeNameWindowPixmap", Id, Display, Id),
        ],
    )
    return composite


def contains(rectangle, point):
    x, y, width, height = rectangle
    return x <= point[0] < x + width and y <= point[1] < y + height


class Window:
    def __init__(self, x, display, composite):
        self.x = x
        self.display = display
        self.composite = composite
        self.root = x.XDefaultRootWindow(display)
        self.screen = x.XDefaultScreen(display)
        self.black = x.XBlackPixel(display, self.screen)
        self.white = x.XWhitePixel(display, self.screen)
        self.failure = None
        self.on_error = ErrorHandler(self.handle_error)
        x.XSetErrorHandler(self.on_error)
        first, second = Int(), Int()
        require(
            composite.XCompositeQueryExtension(display, c.byref(first), c.byref(second))
            and composite.XCompositeQueryVersion(
                display, c.byref(first), c.byref(second)
            )
            and (first.value, second.value) >= (0, 2),
            "X Composite 0.2 or newer is required",
        )
        self.id = x.XCreateSimpleWindow(
            display, self.root, 64, 64, *WINDOW_SIZE, 0, self.black, self.white
        )
        self.gc = x.XCreateGC(display, self.id, 0, None)
        require(self.id and self.gc, "could not create the qualification window")
        self.protocols = x.XInternAtom(display, b"WM_PROTOCOLS", 0)
        self.delete = Id(x.XInternAtom(display, b"WM_DELETE_WINDOW", 0))
        require(
            x.XSetWMProtocols(display, self.id, c.byref(self.delete), 1),
            "could not register WM_DELETE_WINDOW",
        )
        x.XStoreName(display, self.id, b"Glide X11 qualification")
        x.XSelectInput(
            display,
            self.id,
            KEY_PRESS_MASK
            | BUTTON_PRESS_MASK
            | EXPOSURE_MASK
            | STRUCTURE_NOTIFY_MASK
            | FOCUS_CHANGE_MASK,
        )
        colormap = x.XDefaultColormap(display, self.screen)
        self.colors = []
        for name in (b"#1f65d6", b"#f7a427"):
            visual, exact = Color(), Color()
            require(
                x.XAllocNamedColor(
                    display, colormap, name, c.byref(visual), c.byref(exact)
                ),
                "could not allocate the capture colors",
            )
            self.colors.append(visual.pixel)
        require(len({*self.colors, self.white}) == 3, "capture colors are not distinct")
        # Automatic redirection permits a window manager to keep its own compositing policy.
        composite.XCompositeRedirectWindow(display, self.id, 0)
        x.XMapWindow(display, self.id)
        self.sync()

    def handle_error(self, _, error):
        event = error.contents
        self.failure = (
            f"X11 error {event.error_code} on request "
            f"{event.request_code}/{event.minor_code}"
        )
        return 0

    def sync(self):
        self.x.XSync(self.display, 0)
        require(self.failure is None, self.failure)

    def fill(self, rect, pixel):
        self.x.XSetForeground(self.display, self.gc, pixel)
        self.x.XFillRectangle(self.display, self.id, self.gc, *rect)

    def text(self, x, y, value, pixel):
        encoded = value.encode("ascii")
        self.x.XSetForeground(self.display, self.gc, pixel)
        self.x.XDrawString(self.display, self.id, self.gc, x, y, encoded, len(encoded))

    def draw(self, message, pattern, controls=True):
        self.fill((0, 0, *WINDOW_SIZE), self.white)
        self.text(24, 34, "Glide X11 qualification", self.black)
        self.text(24, 65, message, self.black)
        for patch, pixel in zip(PATCHES, pattern):
            self.fill(patch, pixel)
        if controls:
            self.fill(ARM, self.black)
            self.fill(STOP, self.black)
            self.text(42, 174, "Arm capture preview", self.white)
            self.text(236, 174, "Stop (Esc)", self.white)
        self.sync()

    def translate(self, source, destination, point):
        x, y, child = Int(), Int(), Id()
        require(
            self.x.XTranslateCoordinates(
                self.display,
                source,
                destination,
                *point,
                c.byref(x),
                c.byref(y),
                c.byref(child),
            ),
            "coordinate translation reached a different X screen",
        )
        return x.value, y.value

    def geometry(self, drawable):
        root = Id()
        x, y = Int(), Int()
        width, height, border, depth = Unsigned(), Unsigned(), Unsigned(), Unsigned()
        require(
            self.x.XGetGeometry(
                self.display,
                drawable,
                c.byref(root),
                c.byref(x),
                c.byref(y),
                c.byref(width),
                c.byref(height),
                c.byref(border),
                c.byref(depth),
            ),
            "could not read the probe drawable geometry",
        )
        return width.value, height.value

    def has_focus(self):
        focus, revert = Id(), Int()
        self.x.XGetInputFocus(self.display, c.byref(focus), c.byref(revert))
        return focus.value == self.id

    def capture(self, pattern):
        pixmap = self.composite.XCompositeNameWindowPixmap(self.display, self.id)
        self.sync()
        digest = hashlib.sha256()
        try:
            width, height = self.geometry(pixmap)
            for (x, y, patch_width, patch_height), expected in zip(PATCHES, pattern):
                require(
                    x + patch_width <= width and y + patch_height <= height,
                    "capture swatches fall outside the backing pixmap",
                )
                # ZPixmap=2. The drawable is the probe's own backing pixmap, never the root.
                image = self.x.XGetImage(
                    self.display, pixmap, x, y, patch_width, patch_height, Id(-1), 2
                )
                require(image, "could not read the probe backing pixmap")
                try:
                    for row in range(patch_height):
                        for column in range(patch_width):
                            pixel = self.x.XGetPixel(image, column, row)
                            require(
                                pixel == expected,
                                "captured swatch pixels differ from the drawing",
                            )
                            digest.update(pixel.to_bytes(4, "big"))
                finally:
                    self.x.XDestroyImage(image)
        finally:
            self.x.XFreePixmap(self.display, pixmap)
        self.sync()
        return digest.hexdigest()


class Qualification:
    def __init__(self, window, self_test, display_number, server):
        self.window = window
        self.self_test = self_test
        self.display_number = display_number
        self.pending = None
        self.recent_revocation = None
        self.captures = []
        self.interruptions = []
        self.completed = []
        self.closed = False
        self.result = {
            "schema": 1,
            "mode": "xvfb-self-test" if self_test else "local-xorg-operator-run",
            "server": server,
            "operator_attested_physical_console": not self_test,
            "physical_qualification": False,
            "capture_source": "XComposite backing pixmap of the probe window",
            "captures": self.captures,
            "interruptions": self.interruptions,
            "completed": self.completed,
            "passed": False,
        }

    def current_step(self):
        return STEPS[len(self.completed)] if len(self.completed) < len(STEPS) else None

    def draw(self):
        step = self.current_step()
        if self.pending:
            self.window.draw(ARMED_MESSAGES[step], self.pending["pattern"])
        elif step == "close":
            self.window.draw(
                "Close this window using the window manager.",
                self.window.colors,
                controls=False,
            )
        else:
            self.window.draw(f"Paused. Click Arm to check {step}.", self.window.colors)

    def may_preview(self, permit):
        return permit is not None and permit is self.pending

    def arm(self, event, point, origin):
        window = self.window
        if not window.has_focus() or self.current_step() == "close":
            return
        output = None
        if not self.self_test:
            verify_session(self.display_number)
            width, height = window.geometry(window.id)
            bottom_right = (origin[0] + width - 1, origin[1] + height - 1)
            output = next(
                (
                    name
                    for name, bounds in physical_outputs().items()
                    if contains(bounds, origin) and contains(bounds, bottom_right)
                ),
                None,
            )
            require(
                output,
                "move the entire probe window onto a qualifying output and retry",
            )
            require(
                window.has_focus(),
                "probe lost focus before capture; retry with it focused",
            )
            require(
                window.translate(window.id, window.root, (0, 0)) == origin,
                "probe moved before capture; retry with it stationary",
            )
        pattern = window.colors[:: (-1 if len(self.captures) % 2 else 1)]
        window.draw(ARMED_MESSAGES[self.current_step()], pattern)
        digest = window.capture(pattern)
        require(window.has_focus(), "probe lost focus during capture")
        self.pending = {"sequence": len(self.captures) + 1, "pattern": pattern}
        require(
            not self.may_preview(self.recent_revocation),
            "a revoked preview was reactivated",
        )
        self.captures.append(
            {
                "sequence": self.pending["sequence"],
                "output": output,
                "window_origin": list(origin),
                "arm_press_root": [event.x_root, event.y_root],
                "arm_press_local": list(point),
                "swatch_sha256": digest,
            }
        )

    def interrupt(self, reason, **details):
        if self.pending is None:
            return
        permit = self.pending
        require(self.may_preview(permit), "the probe did not have a pending preview")
        self.pending = None
        require(not self.may_preview(permit), "the interrupt left a live preview")
        self.recent_revocation = permit
        self.interruptions.append(
            {
                "reason": reason,
                "sequence": permit["sequence"],
                "preview_revoked": True,
                **details,
            }
        )
        if reason == self.current_step():
            self.completed.append(reason)

    def close(self, method):
        self.interrupt("close")
        if self.current_step() == "close":
            require(self.pending is None, "close left a live preview")
            self.completed.append("close")
        self.result["close_event"] = method
        self.closed = True

    def handle(self, event):
        window = self.window
        if event.type == CLIENT_MESSAGE:
            message = event.client
            if (
                message.window == window.id
                and message.message_type == window.protocols
                and message.format == 32
                and message.data[0] == window.delete.value
            ):
                self.close("WM_DELETE_WINDOW")
            return
        if event.type in (DESTROY_NOTIFY, UNMAP_NOTIFY):
            change = event.change
            if (
                change.event == window.id
                and change.window == window.id
                and not change.send_event
            ):
                if event.type == DESTROY_NOTIFY:
                    self.close("DestroyNotify")
                else:
                    self.interrupt("unmap")
            return
        if event.type == FOCUS_OUT:
            focus = event.focus
            if (
                focus.window == window.id
                and not focus.send_event
                and focus.mode not in (NOTIFY_GRAB, NOTIFY_UNGRAB)
                and focus.detail != NOTIFY_INFERIOR
            ):
                self.interrupt("focus-loss", event="FocusOut")
                self.draw()
            return
        if event.type == EXPOSE:
            self.draw()
            return
        if event.type not in (BUTTON_PRESS, KEY_PRESS):
            return
        press = event.input
        if (
            press.window != window.id
            or press.root != window.root
            or not press.same_screen
        ):
            return
        if press.send_event and not self.self_test:
            return
        if event.type == KEY_PRESS:
            if window.x.XLookupKeysym(c.byref(press), 0) == 0xFF1B:
                self.interrupt("stop", control="Escape")
                self.draw()
            return
        if press.detail != 1:
            return
        root_point = (press.x_root, press.y_root)
        local = window.translate(window.root, window.id, root_point)
        origin = window.translate(window.id, window.root, (0, 0))
        if local != (press.x, press.y) or local != (
            root_point[0] - origin[0],
            root_point[1] - origin[1],
        ):
            self.interrupt("coordinate-change")
            self.draw()
            return
        if self.pending:
            if contains(STOP, local):
                self.interrupt("stop", control="button")
            else:
                self.interrupt(
                    "takeover", press_root=list(root_point), press_local=list(local)
                )
            self.draw()
        elif contains(ARM, local):
            self.arm(press, local, origin)


def read_event(window, timeout):
    if not window.x.XPending(window.display):
        fd = window.x.XConnectionNumber(window.display)
        if not select.select([fd], [], [], timeout)[0]:
            return None
        if not window.x.XPending(window.display):
            return None
    event = Event()
    window.x.XNextEvent(window.display, c.byref(event))
    return event


def interactive(probe, timeout):
    deadline = time.monotonic() + timeout
    while not probe.closed:
        remaining = deadline - time.monotonic()
        require(remaining > 0, "operator run timed out")
        event = read_event(probe.window, remaining)
        if event is not None:
            probe.handle(event)


def self_test(probe):
    window = probe.window
    x, display = window.x, window.display
    # The test has already verified its peer is Xvfb. Focus changes target two
    # probe-owned windows, and input events are queued inside this process only.
    spare = x.XCreateSimpleWindow(
        display, window.root, 12, 12, 24, 24, 0, window.black, window.white
    )
    x.XMapWindow(display, spare)
    expected_origin = (64, 64)

    def focus(target):
        x.XSetInputFocus(display, target, 0, 0)
        window.sync()

    def queue(event):
        x.XPutBackEvent(display, c.byref(event))
        probe.handle(read_event(window, 0.5))

    def input_event(event_type, point, detail):
        event = Event()
        event.input.type = event_type
        event.input.send_event = 1
        event.input.display = display
        event.input.window = window.id
        event.input.root = window.root
        event.input.x, event.input.y = point
        event.input.x_root = expected_origin[0] + point[0]
        event.input.y_root = expected_origin[1] + point[1]
        event.input.detail = detail
        event.input.same_screen = 1
        return event

    def arm():
        point = (ARM[0] + 1, ARM[1] + 1)
        queue(input_event(BUTTON_PRESS, point, 1))
        require(probe.pending is not None, "self-test did not arm a new preview")
        capture = probe.captures[-1]
        require(
            capture["window_origin"] == list(expected_origin)
            and capture["arm_press_local"] == list(point),
            "self-test received an incorrect root-to-window translation",
        )

    focus(window.id)
    arm()
    queue(input_event(BUTTON_PRESS, (PATCHES[0][0], PATCHES[0][1]), 1))
    expected_origin = (153, 117)
    x.XMoveWindow(display, window.id, *expected_origin)
    window.sync()
    arm()
    escape = x.XKeysymToKeycode(display, 0xFF1B)
    require(escape, "Xvfb keyboard map does not contain Escape")
    queue(input_event(KEY_PRESS, (30, 105), escape))
    arm()
    focus(spare)
    deadline = time.monotonic() + 2
    while probe.pending and time.monotonic() < deadline:
        event = read_event(window, max(deadline - time.monotonic(), 0))
        if event is not None:
            probe.handle(event)
    require(probe.current_step() == "close", "Xvfb FocusOut did not revoke the preview")
    require(
        len({capture["swatch_sha256"] for capture in probe.captures}) == 2,
        "the capture did not distinguish both swatch arrangements",
    )
    deadline = time.monotonic() + 2
    x.XDestroyWindow(display, window.id)
    window.sync()
    while not probe.closed and time.monotonic() < deadline:
        event = read_event(window, max(deadline - time.monotonic(), 0))
        if event is not None:
            probe.handle(event)
    require(
        probe.closed and probe.result.get("close_event") == "DestroyNotify",
        "Xvfb did not deliver the own-window destroy event",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument(
        "--physical",
        action="store_true",
        help="opt in from an attended physical Xorg console",
    )
    modes.add_argument(
        "--self-test",
        action="store_true",
        help="exercise the probe on a disposable Xvfb server",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=180,
        help="operator deadline in seconds (default 180)",
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    result = {
        "schema": 1,
        "mode": "xvfb-self-test" if args.self_test else "local-xorg-operator-run",
        "physical_qualification": False,
        "passed": False,
    }
    display = None
    try:
        require(sys.platform == "linux", "the probe requires Linux")
        name = os.environ.get("DISPLAY", "")
        match = DISPLAY_NAME.fullmatch(name)
        require(match, "set DISPLAY to the local X11 session's Unix-socket display")
        x = load_x11()
        display = x.XOpenDisplay(name.encode("ascii"))
        require(display, "could not open the specified local X display")
        server = server_process(x.XConnectionNumber(display))
        result["server"] = server
        if args.self_test:
            require(server == "Xvfb", "self-test requires a disposable Xvfb server")
        else:
            require(
                server == "Xorg",
                f"server {server} cannot provide physical Xorg evidence",
            )
            verify_session(match[1])
            physical_outputs()
        window = Window(x, display, load_composite())
        probe = Qualification(window, args.self_test, match[1], server)
        result = probe.result
        if args.self_test:
            self_test(probe)
        else:
            interactive(probe, args.timeout)
        require(
            probe.completed == list(STEPS),
            "qualification window closed before all checks passed",
        )
        result["passed"] = True
        result["physical_qualification"] = args.physical
    except (
        ProbeError,
        OSError,
        subprocess.SubprocessError,
        KeyboardInterrupt,
    ) as error:
        result["error"] = str(error) or "interrupted"
    finally:
        if display:
            x.XCloseDisplay(display)
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
