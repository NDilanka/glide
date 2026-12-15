# Native Stop in the Linux X11 preview

Run either preview from the repository root on Linux with Rust and Xvfb installed.

```sh
cargo run --locked -p glide-fixture
cargo run --locked -p glide-fixture -- --continuous
```

Each fixture session starts its own cookie-authenticated, Unix-socket-only Xvfb. Both previews render a red **STOP PREVIEW** strip in a host-owned X11 window directly below the 640 × 480 target. The virtual display is 640 × 520. The provider receives only the target pixels. The command runs headlessly and prints its preview results.

Clicking the strip, moving the pointer in the target, pressing a target key or mouse button, losing target focus, or removing either window revokes the session's Stop handle. An independent listener handles these events during inference. The host checks the pending event queue, window geometry, stacking order and control visibility during capture and commit recapture. Interruption latches the fixture closed. A new preview creates a fresh fixture.

## Verify cancellation and capture boundaries

```sh
cargo test --locked -p glide-fixture x11::controls::tests
```

The first test waits until inference has started, sends a button event through X11 to the exact control or target window, and waits for the provider to observe cancellation. It then has the provider return a late click and verifies that the runtime discards it. The second test verifies every captured target pixel, reads the Stop window to check its painted label and background through repaint, and attempts to commit ready proposals immediately after Stop, focus loss, or control removal.

The test events are window-directed and synthetic. Qualification covers the private Xvfb fixture. Physical mouse and keyboard takeover and host desktops require separate qualification.


## Guarded typing and scrolling

```sh
cargo run --locked -p glide-fixture -- --guarded-input
cargo run --locked -p glide-fixture -- --guarded-input --execute-fixture
cargo test --locked -p glide-fixture x11::form::tests
```

The first command previews five actions. The second explicitly authorizes typing `go` into the fixture's text field, scrolling the directory down twice, and scrolling up once. Its first visible entry changes from 1 to 2. Both commands keep the native Stop strip available. Each character or wheel notch needs its own current observation. Typing supports 32 unmodified lowercase ASCII letters in this fixture. The directory displays five entries at a time.

The supervisor binds each action to its observed pixels, selected control, session and expiry time. The host holds the private X server while validating the focus, target geometry, control visibility and pixels, and through delivery. It sends a key or wheel press/release pair directly to the X11 client that owns the target window. The form decodes the received keycode from the server keymap, checks the pair and repaints itself. Its event queue is separate from the Stop listener. The qualification tests check text and row readback, per-control pixel changes, unchanged cursor position, and empty delivery queues when Stop arrives before dispatch.

This delivery path requires a cooperating application that handles directed synthetic X11 events. A Stop that arrives between two characters or wheel notches blocks subsequent actions. An event pair already dispatched may take effect.
