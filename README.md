# Glide

**Open-source, cross-platform, model-agnostic computer-use runtime.**

Glide is an MIT-licensed desktop AI runtime built from first principles as an open alternative to closed real-time computer-use agents like OpenAI Skydive. It combines continuous screen perception, full-duplex voice and text control, deterministic local safety supervision, and instant human takeover behind a model-independent interface.

> Pin Coral, then create a document containing “Field notes are ready.”

[Releases](https://github.com/NDilanka/glide/releases) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Launcher guide](LAUNCHER.md) · [Contributing](CONTRIBUTING.md)

## Key features

- **Cross-platform native support.** Designed for Windows, Linux (X11 and Wayland), and macOS, with native capture, accessibility, and input adapters per OS.
- **Model-agnostic architecture.** Swap planning, visual grounding, and speech models behind a clean provider contract. Run local CPU or GPU models (Qwen2.5, Whisper, Vosk, Parakeet, MiniCPM-o) or hosted providers (OpenAI Realtime, Claude, Gemini, or custom OpenAI-compatible endpoints) without changing the desktop runtime.
- **Local-first and privacy-respecting.** Runs locally on CPU with no API key required by default. Local-only sessions never fall back to remote services. Protected windows and sensitive screens are filtered before inference.
- **Continuous visual perception.** Watches authorized windows continuously using changed-region tracking, fresh pixel validation, and bounded frame queues instead of a slow stop-and-wait screenshot loop.
- **Full-duplex voice and text control.** Direct Glide by speaking or typing, interrupt mid-sentence, change instructions while actions are running, and get live spoken or text replies grounded in what is on screen.
- **Deterministic local supervisor and instant human takeover.** Models only propose actions and never hold direct OS input handles. A local Rust supervisor verifies permissions, window identity, focus, pixels, and expiry before every action. Moving your mouse, pressing Escape, or clicking Stop immediately revokes pending work and stays paused until you explicitly resume.
- **Reviewable multi-step workflows and independent verification.** Plan multi-step tasks across desktop apps, browsers, and real office files (DOCX, XLSX, PDF), review and approve once, and independently verify the actual result on screen or disk.
- **Live visual annotations and click-through overlays.** Highlight targets, circle controls, and display status directly on screen without stealing focus or leaking overlay pixels back into the model.
- **App-scoped background control.** Target named controls inside an explicitly authorized application via native accessibility APIs without stealing foreground focus or hijacking your mouse pointer.
- **Python SDK and MCP server.** Embed Glide's reviewable planner and safety checks in Python applications or connect any MCP client (`glide_propose_plan`) under the same permission and cancellation rules.

## How it works

```text
 Native capture -> privacy filter -> permitted observation
                                            |
                                            v
                                     inference router
                         (local CPU/GPU or hosted model adapters)
                                            |
                                      proposed action
                                            |
                                            v
 Local consent, scope, mode, Stop -> Rust local supervisor <- fresh view
                                            |
                         preview / app action / pointer & keys
                                            |
                              independent effect check
```

1. **Perception stays decoupled from inference.** Capture tracks visible pixel changes and display geometry independently of model latency, keeping only the newest useful frame.
2. **Models propose, the supervisor decides.** Every adapter translates model output into a typed proposal or abstention. The local supervisor owns permission lifetimes, checks target freshness immediately before dispatch, and drops stale or unauthorized actions.
3. **Cancellation is always local.** Stop, Escape, or physical takeover revokes pending authority immediately without waiting for a model, network request, or speech decoder. Switching providers pauses the session until you explicitly resume.

See [ARCHITECTURE.md](ARCHITECTURE.md) for module boundaries, frame freshness rules, and provider contracts.

## Quick start

### Windows 11 (x64)

Download `Glide-Windows-x64.zip` from the [latest release](https://github.com/NDilanka/glide/releases), extract it, and run setup:

```powershell
windows\Setup-Language.cmd
windows\Start-Glide-Preview.cmd
```

Requires Python 3.14 x64 (with Tk and the `py` launcher) and Microsoft Edge. Word DOCX generation uses Microsoft Word; spreadsheets and PDFs use LibreOffice Calc in WSL and Poppler's `pdftotext`. See [windows/README.md](windows/README.md) for full setup details.

### Linux (x86-64)

Requires Python 3.12 with Tk, `uv`, stable Rust, a C linker, English Tesseract OCR data, Chromium system libraries, LibreOffice Writer/Calc, and Poppler's `pdftotext`. From a checkout:

```sh
bash language/setup.sh
```

The setup script installs the pinned local CPU model (1.1 GB Qwen2.5 1.5B) and prints the command to launch the preview chooser. See [LAUNCHER.md](LAUNCHER.md) for optional local voice models (Vosk, Whisper, Parakeet) and launcher flags.

### macOS (14.2+)

Glide includes an AppKit and ScreenCaptureKit capture fixture and protocol test suite under [native/macos/](native/macos/README.md):

```sh
python3 -m venv .venv-mac-capture
.venv-mac-capture/bin/python -m pip install Pillow
sh native/macos/build.sh
.venv-mac-capture/bin/python native/macos/ask.py \
  --native native/macos/.build/GlideWindowCapture.app/Contents/MacOS/GlideWindowCapture
```

### Python SDK and MCP server

Propose and validate reviewable plans directly from Python or expose Glide as a local MCP server (`glide_propose_plan`):

```python
from threading import Event
from sdk import ReviewPlanner

stop = Event()
proposal = ReviewPlanner().propose("Archive Atlas, then pin Fern.", stop=stop)
print(proposal)
```

```sh
python3 -I -B "$(pwd)/sdk/mcp.py"
```

See [sdk/README.md](sdk/README.md) for model-backed planning, cancellation events, and MCP client configuration.

## Supported workflows and interfaces

| Interface | What it covers | Docs |
| --- | --- | --- |
| Reviewed workflows | Multi-step planning and verified real DOCX, XLSX, PDF, and simulated desktop tasks on CPU | [language/README.md](language/README.md) |
| Live lab and annotations | Disposable app exploration, visual markup, and one-use reviewed replay | [live/README.md](live/README.md) |
| Model provider interchange | Local multi-model CPU streaming and pluggable visual/audio provider contracts | [providers/README.md](providers/README.md) |
| App-scoped background control | Targeted control inside a cooperating app without moving foreground focus or pointer | [background/README.md](background/README.md) |
| Optional local voice | Streaming speech, mid-sentence corrections, and live screen-grounded Q&A | [voice/SETUP.md](voice/SETUP.md) |
| SDK and MCP server | Embeddable Python planner and stdio JSON-RPC MCP tool | [sdk/README.md](sdk/README.md) |

## Contributing

Glide is built in the open under the MIT license, and contributions from indie open-source builders are welcome across every layer:

- **macOS hardware testing and native input:** Verify ScreenCaptureKit permissions, Accessibility input, physical takeover, and side-by-side benchmarks on real Macs.
- **OS backends:** Native Windows foreground control, Wayland compositor support, and multi-monitor DPI scaling.
- **Model adapters:** Add and benchmark local and hosted multimodal, vision, and streaming audio providers behind the Rust and Python provider contracts.
- **Real-time voice:** Improve room-level endpoint detection, echo cancellation, and low-latency voice interruption.

See [CONTRIBUTING.md](CONTRIBUTING.md) and [DEVELOPMENT.md](DEVELOPMENT.md) to run tests locally.

---

## Roadmap

| Milestone | Scope | Status |
| --- | --- | --- |
| 0. Isolated control loop | Rust core supervisor, pixel-only grounding, local Stop, stale-action rejection, isolated X11 fixture | Verified |
| 1. Offline model interchange | Versioned provider contract, multi-format coordinate normalization, mid-request provider switching, dry-run default | Verified |
| 2. Continuous observation | Concurrent capture during inference, changed-region tracking with full-frame fallback, moving-target queues | Verified in isolation |
| 3. App-scoped background control | Cooperating two-window app control with focus and pointer preservation | Cooperating app verified; OS adapters in progress |
| 4. Local Linux and Windows preview | CPU-only local planner, reviewed workflows, real DOCX/XLSX/PDF verification, launcher, native X11 overlay, Windows supervisor tests | Alpha shipped; full native desktop qualification in progress |
| 5. Cross-platform and full-duplex | Native macOS, Wayland, general foreground Windows/Linux control, reliable room-level streaming voice, opt-in hosted multimodal providers | In progress |
| 6. Reproducible public release | Packaged SDK, MCP front end, adapter guide, cross-platform benchmarks, and clean-checkout verification | SDK and MCP working; full cross-platform release planned |

See [ROADMAP.md](ROADMAP.md) for the complete milestone acceptance criteria.

## Current stage

Glide is currently an **early open-source pre-release** (`v0.1.0-alpha.2` published on GitHub, with active work continuing on the `development/alpha3` branch).

### What works and is verified today

- **Public alpha (`v0.1.0-alpha.2`) on Windows 11 and Linux x86-64:** Local CPU-only planning (Qwen2.5 1.5B, no API key), reviewed multi-step workflows, real DOCX/XLSX/PDF creation with independent file readback, Live lab with screenshot annotations, two-model local CPU interchange (21/21 trials passing on Windows and Linux), and the Python SDK and MCP server.
- **Evaluations:** 18/18 alpha.2 acceptance cases on both platforms, 22/24 on the blind English request benchmark before spreadsheet fixes, 96/96 regression cases passing (73 verified operations per host), and 32/32 paired moving-queue layouts passing in continuous observation tests.
- **Active development branch (`development/alpha3`, 404 automated tests passing):** Expanded 8-tool launcher adding Find on screen (window OCR), Document workbench, Local web app control, Moving download queue (with real selected-file copying and DOCX follow-up), Voice steering with mid-sentence corrections, Live conversation, first verified live voice action and spoken correction on Windows, and an initial native Linux X11 click-through highlight overlay.

### What is still in progress and open limitations

- **macOS hardware testing (help wanted):** The maintainer does not own a Mac. The ScreenCaptureKit capture fixture, protocol tests, and macOS CI smoke workflow are in the repo, but native macOS permissions, Accessibility input, physical takeover, and any head-to-head Skydive comparison have not yet been verified on real Mac hardware.
- **Real-time room voice:** Manual Stop and Escape are reliable and should stay available. Live microphone recognition accuracy, endpoint detection, and voice-only Stop across rooms and speakers are still under active development.
- **General desktop control and Wayland:** Broad foreground control across arbitrary third-party applications, desktop-wide physical takeover across multi-monitor scaled setups, physical Wayland sessions, and hosted multimodal API qualification remain open goals.

[Build and test](DEVELOPMENT.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Desktop lab](sim/README.md) · [Third-party notices](THIRD_PARTY.md) · [MIT license](LICENSE)
