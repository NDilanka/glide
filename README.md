# Glide

**Plan desktop actions in plain English, review them, and check the result.** Glide is an MIT-licensed, local-first computer-use runtime for Windows and Linux. This alpha runs on a CPU and needs no API key.

> Pin Coral, then create a document containing “Field notes are ready.”

[![Glide plans two actions, pins a note in the simulator and verifies a real DOCX](evidence/glide-demo.gif)](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.1/glide-launch.mp4)

[Download the alpha](https://github.com/NDilanka/glide/releases/tag/v0.1.0-alpha.1) · [Watch the 29-second demo](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.1/glide-launch.mp4) · [Read the evidence](eval/README.md)

The recording shortens waiting time. Notes runs in a disposable simulator. LibreOffice Writer creates the DOCX, and Glide opens the saved file to check the text.

## Development preview

The source tree includes features beyond the alpha.1 download. [Live lab](live/README.md) predicts outcomes on disposable copies, watches the view during inference and verifies one-use replay. The [speech preview](voice/README.md) can draft a command and request Stop. [Model providers](language/PROVIDERS.md) include a streaming chat endpoint. [Windows UI Automation](native/README.md) has separate, app-scoped qualification tools. See [measurements and unresolved limitations](evidence/live/README.md).

## Try it

**Windows 11 x64.** Download `Glide-Windows-x64.zip` from the release, extract it, and open `windows\Setup-Language.cmd`. Then open `windows\Start-Language.cmd`. You need Python 3.14 x64 with Tk and the Python launcher, plus Edge. Word document creation requires installed Microsoft Word, closed before the run. Spreadsheet creation requires LibreOffice Calc in your default WSL distribution. The bundle is unsigned. See the [Windows guide](windows/README.md) for the setup check and component requirements.

**Linux x86-64.** Use Python 3.12 with Tk, uv, recent stable Rust, a system linker, English Tesseract data, Chromium system libraries, and a graphical session. Install LibreOffice Writer and Calc for office tasks. Run this from a checkout.

```sh
bash language/setup.sh
```

The installer prints the launch command. Both platforms download a pinned 1.1 GB model and dependencies at setup. Planning and visual grounding run locally. The applications you use can have their own network, telemetry and account settings.

1. Enter an instruction and choose **Plan**. Check each target, cell and document string.
2. Choose **Run approved plan** to execute it once. Editing the text invalidates the plan. An incorrect proposal can be discarded by editing.
3. **Stop** or Escape while the panel has focus cancels pending work. An action already submitted may finish. Glide checks each result before moving on. There is no global emergency key or rollback.

## Five supported operations

| Try this | Where it runs | What Glide verifies |
| --- | --- | --- |
| Archive Atlas | Temporary Files app | Only the requested file moved to Archive |
| Pin Coral | Temporary Notes app | The specified note became pinned |
| Download Lemon | Temporary browser task | Actual downloaded filename and bytes |
| Create a document containing “Ready for review.” | Microsoft Word on Windows, LibreOffice Writer on Linux | Text in the new DOCX |
| Make a spreadsheet with Pens 7 and Ink 2 | LibreOffice Calc | Ordered labels, values, SUM formula and computed total in a new XLSX |

The three simulated operations each use a fresh desktop with ten named targets in total. Their changes are discarded. Office actions create real files under the displayed output directory. The panel offers no actions for browsing your home directory, editing existing documents, or sending messages. Start with synthetic data. See [supported language and limitations](language/README.md).

## What’s under the hood

- A local Qwen2.5 1.5B model classifies the operation under a constrained grammar. The [planner](language/planner.py) combines that decision with local argument extraction and validation. It can propose up to four steps.
- The [host](language/runtime_host.py) checks the entire plan before dispatch. The [Rust controller](core/examples/browser_loop.rs) uses visual grounding, fresh pixel checks and revocable delivery for the simulator. Office actions use separate application interfaces and file readback.
- The [Rust provider API](core/src/provider.rs) supports interchangeable visual adapters. The alpha panel ships one tested planner configuration. Open-ended control of other apps, global takeover, voice and macOS support remain development goals.

## Evidence and development

In the last blind test before correcting two spreadsheet cases, Glide matched **22 of 24** English requests on each platform. The score includes six correct refusals. The benchmark executed only exact matches and verified 19 actions across 16 successful workflows per platform. After the fixes, both hosts passed the same 96 known regression cases, including 63 workflows and 33 refusals. [See the earlier misses, regression results and scoring rules](eval/README.md).

[Build and test](DEVELOPMENT.md) · [Architecture](ARCHITECTURE.md) · [Roadmap](ROADMAP.md) · [Desktop lab](sim/README.md) · [Third-party notices](THIRD_PARTY.md) · [MIT license](LICENSE)
