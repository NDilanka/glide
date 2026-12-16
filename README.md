# Glide

**Development branch · launch on hold.** The links to alpha.2 below describe the public build. The [development guide](LAUNCHER.md) covers seven entry points including [Voice steering](duplex/STEERING.md), Live conversation and Local web app. Read the [Windows and simulator results](evidence/duplex/README.md), [earlier tests](evidence/alpha3/README.md) and [remaining qualification work](PARITY.md) before trying this checkout. Use a physical Stop control. The new [conversational interruption check](evidence/conversation/README.md) quieted speech on three of three Windows questions. The separate [voice Stop checks](evidence/field/README.md) succeeded on 0/2 “red panda” attempts and 1/3 “Glide cancel” attempts. [How Freefall handles interruptions](voice/FREEFALL.md)

**Development preview** · [Select a local app button by voice](native/web_control/README.md#choose-a-button-by-voice) and approve one click. See [transcription and noisy pauses](evidence/phrases/README.md), [corrections under load and unfamiliar screens](evidence/transfer/README.md), [corrections after a pause](evidence/turns/README.md) and the [original Windows and Linux evidence](evidence/voice-action/README.md).

**Plan desktop actions in plain English, review them, and check the result.** Glide is an MIT-licensed, local-first computer-use runtime for Windows and Linux. This alpha runs on a CPU and needs no API key.

> Pin Coral, then create a document containing “Field notes are ready.”

[![Glide plans two actions, pins a note in the simulator and verifies a real DOCX](evidence/glide-demo.gif)](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.1/glide-launch.mp4)

[Download the alpha](https://github.com/NDilanka/glide/releases/tag/v0.1.0-alpha.2) · [Watch the 29-second demo](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.1/glide-launch.mp4) · [Review the new measurements](evidence/next/README.md)

The recording shortens waiting time. Notes runs in a disposable simulator. LibreOffice Writer creates the DOCX, and Glide opens the saved file to check the text.

## What's in alpha.2

The published preview launcher offers two modes.

- **Reviewed workflows** plans up to four operations. Review the proposed targets and contents, then approve a single run. [Planner settings](language/README.md) lets you switch between the installed model and a local streaming endpoint.
- **Live lab** explores disposable apps and lets you review annotated screenshots before a one-use replay. Try [finding an offscreen dossier](live/SCROLL.md) or [reading a highlighted button with a local visual model](live/REVIEW_READER.md).

[Local speech](voice/SETUP.md) is optional and off by default. **Keep Stop or Escape available.** Speech missed all three attempts in the alpha.2 attended Cancel test. The optional sensitive setting also interrupts on similar words.

[The SDK and MCP tool](sdk/README.md) return reviewable proposals. [Windows accessibility](native/README.md), [isolated X11 input](fixture/README.md), and [Wayland capture](native/platforms/README.md) are separate qualification tools. They do not give the panels unrestricted desktop access.

## Try it

**Windows 11 x64.** Download `Glide-Windows-x64.zip` from the release, extract it, and open `windows\Setup-Language.cmd`. Then open `windows\Start-Glide-Preview.cmd` and select **Open reviewed workflows**. You need Python 3.14 x64 with Tk and the Python launcher, plus Edge. Word document creation requires installed Microsoft Word, closed before the run. Spreadsheets and PDFs require LibreOffice Calc in your default WSL distribution. PDFs also require Poppler’s `pdftotext`. The bundle is unsigned. See the [Windows guide](windows/README.md) for the setup check and component requirements.

**Linux x86-64.** Use Python 3.12 with Tk, uv, recent stable Rust, a system linker, English Tesseract data, Chromium system libraries, and a graphical session. Install LibreOffice Writer and Calc for office tasks and Poppler’s `pdftotext` for PDFs. Run this from a checkout.

```sh
bash language/setup.sh
```

The installer prints the launch command. Both platforms download a pinned 1.1 GB model and dependencies at setup. Planning and visual grounding run locally. The applications you use can have their own network, telemetry and account settings.

1. Enter an instruction and choose **Plan**. Check each target, cell and document string.
2. Choose **Run approved plan** to execute it once. Editing the text invalidates the plan. An incorrect proposal can be discarded by editing.
3. **Stop** or Escape while the panel has focus cancels pending work. An action already submitted may finish. Glide checks each result before moving on. There is no global emergency key or rollback.

## Six reviewed operations

| Try this | Where it runs | What Glide verifies |
| --- | --- | --- |
| Archive Atlas | Temporary Files app | Only the requested file moved to Archive |
| Pin Coral | Temporary Notes app | The specified note became pinned |
| Download Lemon | Temporary browser task | Actual downloaded filename and bytes |
| Create a document containing “Ready for review.” | Microsoft Word on Windows, LibreOffice Writer on Linux | Text in the new DOCX |
| Make a spreadsheet with Pens 7 and Ink 2 | LibreOffice Calc | Ordered labels, values, SUM formula and computed total in a new XLSX |
| Create a PDF containing “Visitor badges are at reception.” | LibreOffice Calc | One-page PDF and extracted text |

The three simulated operations each use a fresh desktop with ten named targets in total. Their changes are discarded. Office actions create real files under the displayed output directory. The panel offers no actions for browsing your home directory, editing existing documents, or sending messages. Start with synthetic data. See [supported language and limitations](language/README.md).

## What’s under the hood

- A local Qwen2.5 1.5B model classifies the operation under a constrained grammar. The [planner](language/planner.py) combines that decision with local argument extraction and validation. It can propose up to four steps.
- The [host](language/runtime_host.py) checks the entire plan before dispatch. The [Rust controller](core/examples/browser_loop.rs) uses visual grounding, fresh pixel checks and revocable delivery for the simulator. Office actions use separate application interfaces and file readback.
- The [Rust provider API](core/src/provider.rs) supports interchangeable visual adapters. The [local model comparison](providers/README.md) tests two GGUFs behind a streaming API. Open-ended control of other applications, global takeover, reliable room speech and macOS support remain development goals.

## Evidence and development

The [alpha.2 acceptance cases](eval/preview_requests.json) matched 18/18 on both platforms, including six refusals and 17 verified actions. They were written with knowledge of the implementation. See the [reports and limitations](evidence/next/README.md).

In the last blind test before correcting two spreadsheet cases, Glide matched **22 of 24** English requests on each platform. The score includes six correct refusals. The benchmark executed only exact matches and verified 19 actions across 16 successful workflows per platform. After the fixes, both hosts passed the same 96 known regression cases, including 63 workflows and 33 refusals. The alpha.2 reruns verified all 73 expected operations on [Linux](evidence/next/regression-linux.json) and [Windows](evidence/next/regression-windows.json). [See the earlier misses, regression results and scoring rules](eval/README.md).

[Build and test](DEVELOPMENT.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Desktop lab](sim/README.md) · [Third-party notices](THIRD_PARTY.md) · [MIT license](LICENSE)
