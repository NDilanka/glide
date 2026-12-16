"""Revocable, click-through guidance on one explicitly identified X11 control.

Use a dedicated python-xlib connection. Capture a Reference at selection time,
then call watch on a worker with a threading.Event for Stop. It draws only on
the selected client's own window tree. Neither operation sends input.
"""

import hashlib
from dataclasses import dataclass, field
from math import isfinite
from threading import Event, Lock
from time import monotonic

from Xlib import X, error
from Xlib.ext import shape

THICKNESS = 3
INTERVAL = 0.04


class Unavailable(ValueError):
    pass


def _geometry(client, control):
    attrs = control.get_attributes()
    if (
        attrs.map_state != X.IsViewable
        or client.get_attributes().map_state != X.IsViewable
    ):
        raise Unavailable("hidden")
    view, target = client.get_geometry(), control.get_geometry()
    position = client.translate_coords(control, 0, 0)
    x, y, w, h = position.x, position.y, target.width, target.height
    if (
        not position.same_screen
        or target.border_width
        or not 0 < w * h <= 128_000
        or x < THICKNESS
        or y < THICKNESS
        or x + w + THICKNESS > view.width
        or y + h + THICKNESS > view.height
    ):
        raise Unavailable("geometry")
    return view.width, view.height, x, y, w, h


def _notice(event, lineage, geometry):
    if getattr(event, "window", None) not in lineage:
        return None
    if event.type in (X.DestroyNotify, X.UnmapNotify, X.ReparentNotify):
        return "hidden"
    if event.type == X.ConfigureNotify and (
        event.window != lineage[-1] or (event.width, event.height) != geometry[:2]
    ):
        return "geometry"
    if event.type == X.FocusOut and event.detail != X.NotifyInferior:
        return "focus"
    if event.type == X.VisibilityNotify and event.state != X.VisibilityUnobscured:
        return "obscured"
    return None


def _digest(display, lineage, geometry):
    # XGetImage directly on an obscured window can return undefined data.
    # Ask the server to copy the control into a private pixmap first. NoExpose
    # confirms that every source pixel was available for that exact copy.
    control = lineage[0]
    width, height = geometry[-2:]
    pixmap = control.create_pixmap(width, height, control.get_geometry().depth)
    try:
        gc = pixmap.create_gc(
            graphics_exposures=True, subwindow_mode=X.IncludeInferiors
        )
        try:
            pixmap.copy_area(
                gc, control, 0, 0, width, height, 0, 0, onerror=error.CatchError()
            )
            display.sync()
            complete = False
            pending = display.pending_events()
            if pending > 128:
                raise Unavailable("changed")
            for _ in range(pending):
                event = display.next_event()
                if event.type == X.NoExpose and event.window.id == pixmap.id:
                    complete = True
                reason = _notice(event, lineage, geometry)
                if reason:
                    raise Unavailable(reason)
            if not complete:
                raise Unavailable("obscured")
            image = pixmap.get_image(0, 0, width, height, X.ZPixmap, 0xFFFFFFFF)
            if image is None:
                raise Unavailable("pixels")
            return hashlib.sha256(image.data).digest()
        finally:
            gc.free()
    finally:
        pixmap.free()


@dataclass(frozen=True)
class Reference:
    display: object
    lineage: tuple
    geometry: tuple
    digest: bytes
    selected_at: float
    _claim: object = field(default_factory=Lock, compare=False, repr=False)

    @classmethod
    def capture(cls, display, client_id, control_id):
        root = display.screen().root.id
        if client_id in (root, control_id, X.NONE) or control_id in (root, X.NONE):
            raise Unavailable("selection")
        control = display.create_resource_object("window", control_id)
        if control.get_geometry().root.id != root:
            raise Unavailable("selection")
        lineage = [control]
        while lineage[-1].id != client_id:
            parent = lineage[-1].query_tree().parent
            if not parent or parent.id == root or len(lineage) >= 24:
                raise Unavailable("selection")
            lineage.append(parent)
        if display.get_input_focus().focus not in lineage:
            raise Unavailable("focus")
        geometry = _geometry(lineage[-1], control)
        return cls(
            display,
            tuple(lineage),
            geometry,
            _digest(display, lineage, geometry),
            monotonic(),
        )


def _reason(ref):
    control, client = ref.lineage[0], ref.lineage[-1]
    if ref.display.get_input_focus().focus not in ref.lineage:
        return "focus"
    geometry = _geometry(client, control)
    if geometry != ref.geometry:
        return "geometry"
    if _digest(ref.display, ref.lineage, geometry) != ref.digest:
        return "contents"
    return None


def watch(ref, stop, *, timeout=3.0, shown=None):
    """Block until the reference expires. A previously retired watch never rearms."""
    if not isinstance(stop, Event) or not isfinite(timeout) or not 0 < timeout <= 15:
        raise ValueError("A bounded timeout and Stop event are required.")
    display, control, client = ref.display, ref.lineage[0], ref.lineage[-1]
    # A stopped, timed-out or refused selection must be explicitly recaptured.
    if not ref._claim.acquire(blocking=False):
        return "retired"
    expires = ref.selected_at + timeout
    previous = []
    outline = None
    colormap = color = None
    try:
        if stop.is_set():
            return "stop"
        if not display.has_extension("SHAPE"):
            return "unsupported"
        version = display.shape_query_version()
        if (version.major_version, version.minor_version) < (1, 1):
            return "unsupported"
        for window in ref.lineage:
            prior = window.get_attributes().your_event_mask
            previous.append((window, prior))
            mask = X.StructureNotifyMask | X.FocusChangeMask
            if window in (client, control):
                mask |= X.VisibilityChangeMask
            window.change_attributes(event_mask=prior | mask)
        if any(
            child.query_tree().parent != parent
            for child, parent in zip(ref.lineage[:-1], ref.lineage[1:], strict=True)
        ):
            return "geometry"
        while True:
            for _ in range(min(64, display.pending_events())):
                event = display.next_event()
                reason = _notice(event, ref.lineage, ref.geometry)
                if reason:
                    return reason
            if stop.is_set():
                return "stop"
            if monotonic() >= expires:
                return "timeout"
            if display.pending_events():
                continue
            reason = _reason(ref)
            if reason:
                return reason
            if outline is None:
                _, _, x, y, w, h = ref.geometry
                t = THICKNESS
                width, height = w + 2 * t, h + 2 * t
                colormap = client.get_attributes().colormap
                if not colormap:
                    return "unsupported"
                allocated = colormap.alloc_named_color("#ff42a5")
                if allocated is None:
                    return "unsupported"
                color = allocated.pixel
                outline = client.create_window(
                    x - t,
                    y - t,
                    width,
                    height,
                    0,
                    X.CopyFromParent,
                    X.InputOutput,
                    X.CopyFromParent,
                    background_pixel=color,
                    override_redirect=True,
                )
                outline.shape_rectangles(
                    shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, []
                )
                ring = [
                    (0, 0, width, t),
                    (0, height - t, width, t),
                    (0, t, t, h),
                    (width - t, t, t, h),
                ]
                outline.shape_rectangles(
                    shape.SO.Set, shape.SK.Bounding, X.Unsorted, 0, 0, ring
                )
                # Require server-confirmed input transparency before making it visible.
                if outline.shape_get_rectangles(shape.SK.Input).rectangles:
                    return "unsupported"
                actual = outline.shape_get_rectangles(shape.SK.Bounding).rectangles
                if {(r.x, r.y, r.width, r.height) for r in actual} != set(ring):
                    return "unsupported"
                if stop.is_set() or monotonic() >= expires:
                    return "stop" if stop.is_set() else "timeout"
                outline.map()
                display.sync()
                if shown is not None:
                    shown.set()
            stop.wait(max(0, min(INTERVAL, expires - monotonic())))
    except Unavailable as exc:
        return str(exc)
    except error.XError:
        return "unavailable"
    finally:
        ignore_missing = error.CatchError(error.BadWindow)
        if outline is not None:
            outline.destroy(onerror=ignore_missing)
        if color is not None:
            colormap.free_colors([color], 0, onerror=error.CatchError())
        for window, mask in previous:
            window.change_attributes(event_mask=mask, onerror=ignore_missing)
        display.sync()
