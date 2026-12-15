# Glide preview launcher

Choose **Open reviewed workflows** to prepare Office and simulated desktop plans and review each action before running them. Choose **Open live lab** to explore a disposable app, review annotated steps and approve a single replay. The chooser starts neither panel until you select it.

The window checks the pinned local planner model, planner Python, English OCR data and desktop Python packages. Reviewed workflows also require the browser controller under `target/release/examples/`. The launcher uses the existing Office and browser setup. It downloads and installs nothing.

## Windows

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

Follow the [voice setup](voice/SETUP.md) in the runtime Python environment. Keep the local Vosk model directory next to `glide_launcher.py` or pass `--speech-model PATH`. The chooser tests whether the catalog recognizer can load the model. The reviewed panel offers microphone controls independently of spoken status. A local speech engine adds spoken status. The Live lab uses voice Stop without spoken status. Enable the microphone in the panel when you want to use it.

If the [keyword verifier](voice/SPOTTER.md) is installed, put its extracted directory next to the launcher or pass `--spotter-model PATH`. The verifier is passed to the panels only when its native library and pinned model files load successfully. Vosk remains usable if the verifier is unavailable.

## Invisible startup check

Replace `glide_launcher.py` with `eval/check_launcher.py` in either platform's command. On a headless Linux machine, prefix the command with `xvfb-run -a`. The check invokes both chooser buttons and starts the actual panel entry points with their Tk windows withdrawn. It fails if a panel tries to start capture or spoken playback during startup. It exercises window startup and the visibility of audio controls without running a plan.
