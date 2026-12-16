"""Verify a visible click-through outline on our own Tk fixture in fresh Xvfb."""

import json
import os
import socket
import struct
import sys
import tkinter as tk
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from Xlib import X
from Xlib.display import Display
from Xlib.ext import xtest
from Xlib.xauth import Xauthority

from native.writer_x11.session import private_display

from .outline import INTERVAL, THICKNESS, Reference, Unavailable, watch

PINK = 0xFF42A5


def _exercise(display_name):
    # Each watcher has its own X connection. Test input uses a separate one
    # and is confined to the peer-verified, cookie-authenticated test server.
    address = "unix/" + display_name
    observer = Display(address)
    app = tk.Tk(screenName=display_name)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        clicked = []
        app.geometry("300x150+30+40")
        app.configure(bg="#eeeeee")
        button = tk.Button(
            app,
            text="Review",
            command=lambda: clicked.append("control"),
            bg="#cccccc",
            activebackground="#cccccc",
            fg="black",
            activeforeground="black",
            borderwidth=0,
            highlightthickness=0,
            relief="flat",
            takefocus=0,
        )
        button.place(x=40, y=40, width=100, height=40)
        app.bind(
            "<ButtonPress-1>",
            lambda event: clicked.append("margin") if event.widget is app else None,
        )
        app.update()
        app.focus_force()
        app.update()
        drawable = observer.create_resource_object("window", app.winfo_id())
        client = drawable.query_tree().parent
        control = observer.create_resource_object("window", button.winfo_id())
        screen = observer.screen().root
        t = THICKNESS
        width, height = 100 + 2 * t, 40 + 2 * t
        ring_area = width * height - 100 * 40

        def mark_count(drawable, x, y, w=width, h=height):
            image = drawable.get_image(x, y, w, h, X.ZPixmap, 0xFFFFFFFF)
            pixels = array("I", image.data)
            assert len(pixels) == w * h
            if (observer.display.info.image_byte_order == X.LSBFirst) != (
                sys.byteorder == "little"
            ):
                pixels.byteswap()
            return sum((pixel & 0xFFFFFF) == PINK for pixel in pixels)

        def corner():
            p = screen.translate_coords(control, -t, -t)
            return p.x, p.y

        def click(x, y):
            xtest.fake_input(observer, X.MotionNotify, root=screen, x=x, y=y)
            xtest.fake_input(observer, X.ButtonPress, 1)
            xtest.fake_input(observer, X.ButtonRelease, 1)
            observer.sync()
            app.update()

        @contextmanager
        def watching(*, timeout=3, stale=False):
            connection = Display(address)
            stop, shown = Event(), Event()
            try:
                app.update()  # Process any Expose from removing the previous ring.
                ref = Reference.capture(connection, client.id, control.id)
                if stale:
                    button.configure(text="Changed before display")
                    app.update()
                job = pool.submit(watch, ref, stop, timeout=timeout, shown=shown)
                try:
                    deadline = monotonic() + 2
                    while not shown.is_set() and not job.done():
                        assert monotonic() < deadline, "The outline did not start."
                        app.update()
                        sleep(0.003)
                    assert shown.is_set() != stale, (
                        job.result() if job.done() else "startup"
                    )
                    yield stop, job
                finally:
                    stop.set()
                    job.result(timeout=2)
                    assert watch(ref, Event(), timeout=1) == "retired"
            finally:
                connection.close()

        assert mark_count(screen, *corner()) == 0
        with watching() as (stop, job):
            old = corner()
            colored = mark_count(screen, *old)
            assert colored == ring_area
            click(old[0] + 1, old[1] + 1)
            assert clicked == ["margin"]
            app.geometry("+420+300")
            app.update()
            new = corner()
            assert new != old and mark_count(screen, *old) == 0
            assert mark_count(screen, *new) == ring_area
            sleep(0.1)
            assert not job.done() and mark_count(screen, *new) == ring_area
            click(new[0] + 50, new[1] + 22)
            assert clicked == ["margin", "control"]
            stop.set()
        assert mark_count(screen, *corner()) == 0

        def retire(change, reason):
            with watching() as (_, job):
                start = monotonic()
                change()
                app.update()
                outcome = job.result(timeout=2)
                assert outcome in reason, outcome
                elapsed = round((monotonic() - start) * 1000, 2)
            return elapsed

        latencies = [retire(lambda: button.configure(text="Updated"), {"contents"})]
        assert mark_count(screen, *corner()) == 0
        with watching(stale=True) as (_, job):
            assert job.result(timeout=1) == "contents"
        assert mark_count(screen, *corner()) == 0
        latencies.append(
            retire(lambda: button.place_configure(x=55), {"geometry", "obscured"})
        )
        assert mark_count(screen, *corner()) == 0
        latencies.append(retire(lambda: app.geometry("320x150"), {"geometry"}))
        assert mark_count(screen, *corner()) == 0

        other = tk.Toplevel(app)
        other.geometry("100x70+830+500")
        app.update()

        def obscure():
            x, y = corner()
            other.geometry(f"100x70+{x + 10}+{y + 10}")
            other.lift()

        latencies.append(retire(obscure, {"obscured"}))
        probe = Display(address)
        try:
            try:
                Reference.capture(probe, client.id, control.id)
            except Unavailable as exc:
                assert str(exc) == "obscured"
            else:
                raise AssertionError("An already obscured target was accepted.")
        finally:
            probe.close()
        other.geometry("100x70+830+500")
        app.update()
        assert mark_count(screen, *corner()) == 0

        def focus_roundtrip():
            other.focus_force()
            app.update()
            app.focus_force()

        latencies.append(retire(focus_roundtrip, {"focus"}))
        assert mark_count(screen, *corner()) == 0

        old = corner()
        latencies.append(retire(app.withdraw, {"hidden", "focus"}))
        assert mark_count(screen, *old) == 0
        app.deiconify()
        app.update()
        app.focus_force()
        app.update()
        with watching(timeout=0.18) as (_, job):
            assert mark_count(screen, *corner()) == ring_area
            assert job.result(timeout=2) == "timeout"
        assert mark_count(screen, *corner()) == 0
        with watching() as (stop, job):
            start = monotonic()
            stop.set()
            assert job.result(timeout=1) == "stop"
            stop_ms = round((monotonic() - start) * 1000, 2)
        assert mark_count(screen, *corner()) == 0
        probe = Display(address)
        try:
            ref = Reference.capture(probe, client.id, control.id)
            stopped = Event()
            stopped.set()
            shown = Event()
            assert watch(ref, stopped, shown=shown) == "stop" and not shown.is_set()
            ref = Reference.capture(probe, client.id, control.id)
            sleep(0.02)
            assert watch(ref, Event(), timeout=0.01, shown=shown) == "timeout"
            assert not shown.is_set()
        finally:
            probe.close()
        old = corner()
        latencies.append(retire(button.destroy, {"hidden", "unavailable"}))
        assert mark_count(screen, *old) == 0
        return {
            "synthetic": True,
            "private_xvfb": True,
            "control_size_px": [100, 40],
            "captured_outline_pixels": colored,
            "outline_thickness_px": t,
            "poll_interval_ms": round(INTERVAL * 1000),
            "click_through_colored_margin": clicked.count("margin") == 1,
            "click_through_control": clicked.count("control") == 1,
            "followed_move": True,
            "changed_pixels_cleared": True,
            "stale_before_show_refused": True,
            "control_move_cleared": True,
            "client_resize_cleared": True,
            "transient_focus_loss_cleared": True,
            "hidden_cleared": True,
            "timeout_cleared": True,
            "stop_cleared": True,
            "occluded_cleared": True,
            "destroyed_cleared": True,
            "replay_refused": True,
            "already_obscured_refused": True,
            "stopped_or_expired_before_show_refused": True,
            "max_observed_change_to_clear_ms": max(latencies),
            "observed_stop_to_clear_ms": stop_ms,
        }
    finally:
        pool.shutdown()
        app.destroy()
        observer.close()


def main():
    if not __debug__:
        raise RuntimeError("Run the check with assertions enabled.")
    with (
        TemporaryDirectory(prefix="glide-guidance-") as tmp,
        private_display(Path(tmp)) as private,
    ):
        # The shared private-display helper supplies an Xauthority wildcard.
        # python-xlib needs the corresponding FamilyLocal record on this socket.
        auth = Path(private.env["XAUTHORITY"])
        (entry,) = Xauthority(str(auth)).entries
        fields = (
            socket.gethostname().encode(),
            private.env["DISPLAY"][1:].encode(),
            *entry[-2:],
        )
        with auth.open("ab") as stream:
            stream.write(
                struct.pack("!H", 256)
                + b"".join(struct.pack("!H", len(f)) + f for f in fields)
            )
        with patch.dict(os.environ, private.env, clear=True):
            receipt = _exercise(private.env["DISPLAY"])
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
