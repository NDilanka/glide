# Selected-control outline for X11

This Linux prototype draws a three-pixel pink outline around one explicitly identified native child control in a disposable X11 application. A child window carries the outline, so the X server moves it with its application. The outline has an empty input shape before it becomes visible.

Run the qualification from the runtime directory with Python 3.10+, python-xlib, Tk, Xvfb, libX11 and libXtst installed.

```shell
python3 -B -m native.x11_highlight.check
```

The check creates its own cookie-authenticated Xvfb, verifies its local socket peer, and creates a Tk fixture on that display. It measures the mark in pixels and clicks a colored margin pixel and the button center. It also changes the text, moves the window and control, steals and returns focus, occludes the control, hides the window, and expires or stops the outline. Only this fixture check generates input. Its JSON receipt contains aggregate flags, counts and timings.

For integration, provide a dedicated python-xlib display connection and the application and control window IDs from the explicit selection. Call `Reference.capture(display, client_id, control_id)` at selection time, then `watch(reference, stop, timeout=3)` on a worker. Signal the threading event `stop` to dismiss the outline. Each reference allows one presentation attempt. The owner closes its connection when the watch finishes.

The guide polls every 40 ms and checks focus and structure notifications on the selected control and its ancestry. It compares the complete control drawable against a digest taken at selection. X11 must confirm that the entire drawable could be copied into a temporary pixmap. Only the digest, geometry and selected X11 resources are retained between checks. A control needs three pixels of surrounding client space and at most 128,000 pixels. Hover or animation can change the digest and dismiss the mark. A change that starts and finishes between pixel comparisons can go unobserved.

Qualification covers a native child control on an isolated Xvfb server. Client-side virtual controls, compositing window managers, Wayland and physical input require separate qualification.
