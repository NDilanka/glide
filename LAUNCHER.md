# Glide preview launcher

This development checkout includes eight tools. The public alpha.2 has the first two.

- **Reviewed workflows** prepares [Office and simulated desktop plans](language/README.md). Review the targets and contents before running them.
- **Live lab** explores a disposable app. [Mark up the screenshots](live/ANNOTATIONS.md) and review each step before approving a single replay.
- **Find on screen** uses [local text recognition](observer/README.md) in a window or tab you explicitly share. It can highlight a phrase but cannot click it.
- **Document workbench** runs reviewed [typing, scrolling and dragging](native/workbench/README.md) inside its disposable browser editor. Try `Set text to "Agenda", then move Done before Draft, then scroll down 100 pixels.`
- **Local web app** loads a [trusted standalone HTML file](native/web_control/README.md) in an offline copy. Review each click, field entry or menu choice against the latest view. The original stays untouched.
- **[Moving download queue](sim/downloads/README.md)** has two entry points. **Practice downloads** opens six generated files. Try “Save the weather report”, pause with F8, review again and approve. After the save, try “Turn it into a document”. Practice output disappears on close. **Choose files…** opens a picker for local text or Markdown originals and a destination. Approved copies in that folder persist. This panel needs Playwright and a browser. The picker also needs Tk.
- **[Voice steering](duplex/STEERING.md)** combines spoken corrections and typed directions with a read-only pointer. Try “Show the menu actually the toolbar” and type “circle that”. The launcher enables this option when the local voice package is ready.
- **Live conversation** lets you [ask about one shared window or tab](duplex/SESSION.md). Ask a question by typing, or turn on the microphone and try “Glide, what is on the screen?” Opt in separately to hear replies. Changing pixels retire a reply. Escape ends the session.

In Live conversation, try **When I speak over a reply → Quiet and answer my question**. With the microphone and spoken replies on, you can interrupt Glide with a question without a wake word. [Measurements and limits](evidence/conversation/README.md) cover noise, missed words and the difference between quieting a reply and stopping work. Reviewed workflows separately offers an [experimental spoken Stop phrase](voice/CODEWORD.md) when the keyword verifier is installed. Keep a manual Stop control available. See the [latest test results](evidence/field/README.md).

On Windows, **Float controls** in Reviewed workflows and the main Live lab controls offer [Ctrl+Alt+Shift+F10](native/STOP_KEY.md). Opt in on one panel at a time. Closing those controls releases the shortcut. Stop cancels pending work for that panel. Already completed edits can remain.

In Windows Reviewed workflows, **Stop run on Windows input** watches for a change in the session's last input timestamp after approval. A change or read failure stops pending work until you review a new plan. The reader collects no keys or coordinates. Activity sharing the initial timestamp can be missed and synthetic activity can also cause a stop. See the [attended test results](evidence/duplex/README.md).

The window checks the pinned local planner model, planner Python, English OCR data and desktop Python packages. Reviewed workflows also require the browser controller under `target/release/examples/`. The launcher uses the existing Office and browser setup. It downloads and installs nothing.

## Windows

For a shorter first run with Python, Playwright and Edge installed, use [Start-Download-Practice.cmd](windows/Start-Download-Practice.cmd). [Check-Local-Files.cmd](windows/Check-Local-Files.cmd) runs six checks with generated files in temporary directories. Both skip planner, speech and Office setup.

Open [Start-Glide-Preview.cmd](windows/Start-Glide-Preview.cmd) after running [Setup-Language.cmd](windows/Setup-Language.cmd). The launcher defaults to Edge and writes reviewed workflow artifacts under `Results`. It uses a compatible `.speech` environment when one is available, otherwise the `.glide-venv` from setup.

To use paths from a neighboring checkout, open PowerShell in the runtime directory and specify them directly.

```powershell
& '.\.speech\Scripts\python.exe' -B glide_launcher.py `
  --planner-python '..\.glide-plan\Scripts\python.exe' `
  --model '..\language\qwen.gguf' --tessdata '..\tessdata' `
  --speech-model '..\vosk-model-small-en-us-0.15' `
  --spotter-model '..\sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01'
```

## Linux

From the runtime root after running `bash language/setup.sh`, start the chooser with the setup environment.

```bash
"${GLIDE_LANGUAGE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/glide-language}/panel-env/bin/python" -B glide_launcher.py
```

The launcher reads the model and planner environment from the Linux setup cache, uses the installed Playwright Chromium, and writes reviewed workflow artifacts to the cache's `artifacts` directory. Pass `--model`, `--planner-python`, `--tessdata` or `--output-dir` to use different locations.

## Optional voice

For **Local web app** and **Moving download queue**, add `--voice-web --speech-model PATH_TO_VOSK --question-model PATH_TO_WHISPER_BIN` to offer [local spoken selection](native/web_control/README.md#choose-a-button-by-voice). The microphone stays off until you enable it. Select **Wait for Done speaking** if you want time to pause and correct yourself. Each click or save needs separate approval. With these flags the launcher check uses a generated spoken correction in the practice journal.

Add `--review-parakeet DIRECTORY` to `--voice-web` to compare another [local speech reading](duplex/PAIRED_REVIEW.md) in those two panels. This optional model uses more CPU and memory. It does not enable the microphone or approve an action.

The steering panel uses local OCR and streaming Vosk. With pinned local Whisper weights and the speech runtime installed, pass `--verify-steering --question-model PATH_TO_WHISPER_BIN` for an additional check before final pointing. This option can increase latency and decline requests. See [qualification results](evidence/steering/README.md).

Follow the [voice setup](voice/SETUP.md) in the runtime Python environment. Keep the local Vosk model directory next to `glide_launcher.py` or pass `--speech-model PATH`. The chooser tests whether the catalog recognizer can load the model. The reviewed panel offers microphone controls independently of spoken status. A local speech engine adds spoken status. The Live lab uses voice Stop without spoken status. Enable the microphone in the panel when you want to use it.

If the [keyword verifier](voice/SPOTTER.md) is installed, put its extracted directory next to the launcher or pass `--spotter-model PATH`. The verifier is passed to the panels only when its native library and pinned model files load successfully. Vosk remains usable if the verifier is unavailable.

## Invisible startup check

Replace `glide_launcher.py` with `eval/check_launcher.py` in either platform's command. On a headless Linux machine, prefix the command with `xvfb-run -a`. With full dependencies the check exercises all eight choices, including a generated voice and window in the steering panel. The steering check needs FFmpeg with the Flite filter. It withdraws the Tk windows, checks that audio stays off at startup and runs offline browser checks with generated frames and disposable documents.
