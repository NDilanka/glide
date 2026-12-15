# Building and testing Glide

For the interactive text panel, start with the [Linux or Windows setup](README.md#try-it) and [language evaluation](eval/README.md). This page covers the lower-level control loop and fixtures.

Glide is an experimental desktop assistant runtime. The current Rust demo tests continuous observation, provider interchange, preview and cancellation on a disposable Linux display. It uses two deterministic stand-ins for model responses. No keys, model downloads, GPU or existing desktop session are required.

Try the [Desktop lab](sim/README.md) to preview, run and stop three workflows on an offline simulated desktop. [Windows Edge](evidence/sim-windows.json) and [Linux Chromium](evidence/sim-linux.json) each passed 48/48 seeded runs. A separate [two-window demonstration](background/README.md) tests the Rust background-control contract using a cooperating Tk app on a disposable X11 display. The actor follows scripted steps. These experiments do not establish general desktop autonomy.

The separate [local model benchmark](browser/README.md) uses real Chromium downloads, Tesseract LSTM grounding and optional SmolVLM verification. See [Windows instructions](windows/README.md) for the CPU-only Edge runner and [native X11 checks](native/README.md) for attended hardware qualification.

Read the [architecture](ARCHITECTURE.md) for why the runtime owns permission and input, and the [implementation plan](ROADMAP.md) for what comes next.

## Try it

Use a recent stable Rust toolchain with the 2024 edition and a Linux system with Xvfb and its XTEST extension. Cargo downloads the locked dependencies on the first build.

```sh
cargo run --locked -p glide-fixture
cargo run --locked -p glide-fixture -- --execute-fixture
```

The default command previews the three proposed clicks with both adapters. Every line should report zero delivered events. The second command enables clicks only on the private 640 × 480 X server. It checks for exactly one press per target per adapter, at (20, 20), (439, 127) and (620, 460). The moved target and revoked proposal must receive zero clicks in both modes. The fixture closes its own display on return and accepts no desktop or target argument.

## Observe while a reply is pending

```sh
cargo run --locked -p glide-fixture -- --continuous
cargo run --locked -p glide-fixture -- --continuous --execute-fixture
```

The [continuous demo](fixture/src/continuous.rs) holds a worker inside each provider while X11 capture continues. The blue target moves four times. Glide rejects the first answer, skips three intermediate positions and maps a point in a 234 × 154 crop back to (290, 190). The fixture checks the actual event queue. Expect zero presses in preview and exactly one per adapter in execution. An unchanged follow-up frame must produce no second action.

In your own event loop, wrap a session in [Stream](core/src/stream.rs), call `resume_locally` and feed `sample` from the authorized capture backend. Poll `dispatch` for work, run `Work::run` on an inference worker and keep sampling. Return its completion to `finish` on the capture thread. Provide closures for a fresh uncropped view and for permitted delivery. A cancellation can leave a newer frame waiting, so poll again after finishing. Use [the threaded tests](core/tests/continuous.rs) for examples.

## How a request works

1. [The fixture](fixture/src/x11.rs) draws a 40 × 40 button. It owns the target positions and independently checks delivered press events.
2. A [session](core/src/provider.rs) starts paused, scoped to one surface and delivery mode. Explicit local resume creates a new authorization epoch. Selecting a replacement always pauses the session, even if that provider is rejected.
3. The [local supervisor](core/src/lib.rs) checks capture permission and geometry. An approved observation becomes a single-use job. The provider receives the instruction, frame ID, surface size, image rectangle, packed RGB and a read-only cancellation signal. A reply uses pixels relative to the supplied image. Glide translates a valid point to the surface before binding it.
4. [Two simulated models](fixture/src/models.rs) locate the blue rectangle from the pixels and return different response formats. [The adapters](core/src/adapters.rs) normalize them into a point or abstention. The runtime binds a proposed point to the original observation.
5. Before preview or execution, the supervisor consumes the permit and requests a fresh view. It checks the window, authorization, age, geometry and all visible pixels. Preview never calls the input function. Execution goes through the fixture's window checks. An OS event already committed may still land.

## Integrate a local adapter

Implement the [Provider trait](core/src/provider.rs) for an in-process provider or pass a trusted local callable to an existing adapter. Use [the interchange tests](core/tests/interchange.rs) as an external consumer example. The current API accepts version 1 local RGB grounding. Other roles and hosted providers are rejected before capture.

| Adapter | Click | Abstain |
| --- | --- | --- |
| PixelText | `CLICK 320 240` | `NOOP` |
| GridJson | `{"op":"click","x":500,"y":500}` | `{"op":"abstain"}` |

Grid coordinates are integers from 0 through 1000. Each is multiplied by the corresponding image dimension, divided by 1000 and rounded to the nearest pixel, with the far edge capped at the last pixel. Both replies above select the same point on a 640 × 480 image. Invalid replies, extra operations and replies over 1 KiB fail. Quantization can lose precision on larger displays.

Run the job on a worker thread if inference may block. Poll `Request::cancelled()` during long operations and release resources promptly. The runtime rejects a late answer even if the provider ignores cancellation. Only issue a new job when it should replace the previous one. Dropping a session or superseding its observation cancels outstanding jobs.

## Verify

```sh
cargo test --workspace --all-targets --locked
cargo fmt --all --check
cargo clippy --locked --workspace --all-targets -- -D warnings
```

On platforms without Xvfb use `cargo test --locked -p glide-core`. The [offline protobuf tests](core/src/wire.rs) cover Hello and Click metadata separately. They open no socket and cannot execute commands.

## Matched download experiment

```sh
cargo run --release --locked -q -p glide-core --example observe_bench > results.json
python3 scripts/verify_observation.py results.json
```

The [benchmark](core/examples/observe_bench.rs) alternates policy order across 32 seeded layouts. Both policies use the same scheduler, instruction and deterministic RGB detector. The five required views are initial readiness, an obscured target, a loading dialog, a reordered queue and recovered readiness. A duplicate frame and one superseded occlusion update are deliberately skipped. A correct run rejects the delayed first reply, delivers exactly one event after recovery, and leaves precisely the requested file and an unchanged existing file in a temporary directory. Each trial reads back the names and bytes before cleanup.

The [Python checker](scripts/verify_observation.py) independently regenerates target locations and payloads from each seed and checks all receipts, local coordinates, delivery events, files and timing totals. Run it on the [recorded data](evidence/continuous.json) or on a fresh run. The recorded Linux x86-64 release run used Rust 1.100.0.

| Observation strategy | Verified saves | Required views missed | Stray clicks | Full views / crops | RGB bytes received | p50 / p95 to verified save |
| --- | --- | --- | --- | --- | --- | --- |
| Full | 32/32 | 0 | 0 | 160 / 0 | 83,558,400 | 1.709 / 2.367 ms |
| Changed regions | 32/32 | 0 | 0 | 96 / 64 | 54,436,017 | 1.369 / 1.757 ms |

Both arms cancelled all 32 late answers. Cropping reduced provider RGB volume by 34.85% and finished sooner in 30 of 32 pairs in this run. Both arms captured full frames locally. Wall time includes synthetic rendering, detection, file write and readback, and event checks. Percentiles use nearest ranks. The benchmark withholds a completed answer in process, with no simulated wait. The X11 and blocked-worker tests cover concurrency separately. These numbers cannot predict live model latency, compute savings, or performance against Skydive.

## Scope

The in-process provider is trusted code. Locality is a declared capability, not OS-enforced network isolation. The example providers share one deterministic detector. The tests cover format interchange and control behavior. Local model timings cover controlled browser and simulator experiments. Background control is limited to the cooperating Tk application. Physical takeover, native accessibility, general desktop control and voice remain unqualified. Full-frame comparison can reject a valid proposal when unrelated pixels change.
