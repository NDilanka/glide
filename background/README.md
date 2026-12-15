# Background control fixture

Run from the Glide runtime directory on Linux with Rust and its cached workspace dependencies, Python 3 with Tk, Xvfb, and libX11.

```sh
python3 background/run.py
```

The command builds the Rust example offline and prints a JSON report. The [recorded run](../evidence/background.json) shows two verified operations and zero operations across the preview, stale element, unavailable backend, and Stop cases.

The harness creates two Tk windows on an authenticated private Xvfb display with TCP disabled. The harness gives the unrelated window focus before issuing any proposals. Rust communicates with the fixture over private process pipes and receives no display credentials. Its model stand-in selects from numbered control labels. The fixture sets the search value and invokes the chosen result through the application's own UI callbacks. It rechecks the window and widget immediately before acting on its UI thread.

The read-only witness uses a separate X11 connection to sample the real focus owner, root pointer coordinates, and focus and motion notifications for the fixture display. It reads the query, visible results, and opened title from the Tk widgets and checks the unrelated window's text. A successful action requires the expected widget transition and unchanged desktop observations.

This fixture exercises an app-owned semantic bridge. It does not qualify AT-SPI, UI Automation, macOS Accessibility, Wayland, or any physical desktop. The X11 event witness covers the known windows on this disposable display. An application without a supported semantic bridge has no background backend here.
