# Wayland capture qualification

The read-only adapter captures a named output on a private headless Sway compositor. The qualification runs a real Wayland scene and compares every RGB pixel with the generated source image. It requires Linux, Python 3.10 or newer, Sway, Grim, and swaybg. The Python code uses the standard library. This run used Ubuntu 24.04, Sway 1.9, wlroots 0.17.1, Grim 1.4.0 and swaybg 1.2.0.

```sh
python3 native/platforms/check_wayland.py --approve-fixture-output
```

The flag approves the single new virtual output for this qualification. The command creates a temporary runtime directory and starts Sway with its headless backend, pixman renderer, a fixed configuration, and Xwayland disabled. The host checks the compositor PID and UID on its connected Unix sockets. Grim and swaybg receive already-connected Wayland descriptors. The fixture ignores inherited desktop connection settings and directs D-Bus lookups to its private directory. The compositor and painter exit at the end. The report contains dimensions, the expected scene's pixel count and its measured digest.

## Use the capture adapter

Open `PrivateOutput.launch()` as a context manager. The trusted host owns that source. Create a `CaptureSession(source)` and call `approve_fixture_output()` after local approval for this output. `ticket = session.capture()` stages a frame. `frame = session.consume(ticket)` returns the width, height and packed RGB bytes for that capture. Each ticket is single use and expires after two seconds by default. A newer capture supersedes the previous ticket. `session.revoke()` discards pending tickets and inhibits capture until a new approval. A consumer that already received pixels owns those bytes.

The adapter samples the output identity, geometry, scale and transform around capture and again before releasing pixels. It subscribes to Sway output events so a resize followed by a return to the original dimensions also invalidates the approval. The checks cover malformed RGB payloads, initial denial, stale and consumed tickets, resizing a live compositor, concurrent revocation as a real screencopy completes, frame expiry, and compositor shutdown. The expiry check waits beyond the actual two-second deadline. A separate test checks that a socket owned by another process with the same user ID is refused.

The tested scope is this isolated output and its local, host-controlled approval. Capturing a selected window or physical monitor via the desktop's chooser would require separate portal and PipeWire integration. macOS capture, input delivery, arbitrary compositors, and high-DPI or rotated outputs remain unqualified. [Qualification report](wayland-headless-linux.json)
