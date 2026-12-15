# Set up local speech

Run these commands from the Glide runtime folder after completing language setup. The voice setup adds packages to the existing panel environment and checks each model download against its pinned SHA-256 before extraction. It uses fresh folders for the models and refuses an existing destination. Setup runs without using the microphone or speakers.

## Windows

From PowerShell, preview the Vosk setup, then install it.

```powershell
.\windows\Setup-Voice.cmd --dry-run
.\windows\Setup-Voice.cmd --install
```

Open `windows\Start-Voice.cmd` when setup finishes. The launcher uses the model folders in the runtime root. PowerShell 5.1 and an installed Windows desktop speech voice provide spoken status.

## Linux

Use the panel Python printed by `language/setup.sh`. With the default cache location, this is the command sequence.

```sh
panel_python="${GLIDE_LANGUAGE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/glide-language}/panel-env/bin/python"
"$panel_python" -I -B voice/setup.py --dry-run
"$panel_python" -I -B voice/setup.py --install
```

Add `--speech-model "$PWD/vosk-model-small-en-us-0.15" --vocabulary catalog` to your panel launch command. On Debian and Ubuntu, `libportaudio2` provides microphone input and playback, and `espeak-ng` provides spoken status. The voice setup installs Python packages and models. See the speech README for system dependencies and a WAV-only check. [Speech README](README.md)

## Optional stop and cancel keyword model

Add `--keyword` to the initial setup command. To add keyword support after installing Vosk, use `--install --keyword-only`. On Linux, also pass `--spotter-model "$PWD/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"` when starting the panel. Windows voice launchers discover the keyword folder in the runtime root. [Keyword spotter](SPOTTER.md)

Use `--models-dir PATH` to choose a different existing parent folder. In that case, pass the resulting model paths to the panel when launching. If setup reports a dependency version conflict, use a compatible Glide panel environment. Microphone and spoken status consent are separate controls inside the panel.

## Restore voice packages after language setup

Rerunning Linux language setup can remove the optional voice packages. With your installed models in place, use `--repair-deps` to verify their files against the pinned releases and restore only the Python packages. Add `--keyword` if you installed the optional keyword model. Supply your original `--models-dir PATH` if you installed models outside the runtime folder.

```sh
"$panel_python" -I -B voice/setup.py --repair-deps
```

On Windows, use `windows\Setup-Voice.cmd --repair-deps` from the runtime folder. Repair reads existing model folders and uses PyPI for any missing packages. If a model fails verification, choose an empty model location for a fresh installation.
