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

## Optional question verifier

Live conversation works with Vosk alone. For a second local reading of uncertain questions, install `pywhispercpp==1.5.1` in the same panel environment and supply the [base.en Q5_1 model file](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base.en-q5_1.bin). Add `--question-model PATH_TO_GGML_FILE` to `glide_launcher.py` or `python -m duplex.room`. Use the ordinary speech model alongside it. The file is checked against SHA-256 `4baf70dd0d7c4247ba2b81fafd9c01005ac77c2f9ef064e00dcf195d0e2fdd2f` before loading.

To try a larger English model, use the [small.en Q5_1 file](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small.en-q5_1.bin) with the same option. Its SHA-256 is `bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30`. The file is about 190 MB. Model identity comes from the validated contents. The larger model can take several seconds to return even a short question. Check the [paced comparison](../evidence/transcription/README.md#larger-local-model) before choosing it.

For comparison, the same flag accepts a directory with the three int8 ONNX files and tokens.txt from [Zipformer English 2023-06-26](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-en-2023-06-26/tree/11a70a47ec5fd969c17b8d0818681d222a147781). Use `sherpa-onnx==2.0.4` for this backend. The [loader](question_verifier.py) checks the four files. If a requested model fails validation or the package is missing, audio startup fails. Remove the flag to return to the default.

For stricter handling of spoken interruptions, add `--cross-check` alongside `--question-model`. The second recognizer also checks confident questions. Only matching wording that meets the confidence rules can start an automatic local turn. The verification buffer holds up to four seconds including pre-roll. Longer interruptions cannot be answered automatically in this mode. When wording is uncertain, use **Review wording** or type the question. Two recognizers can make the same mistake. See [results and timing](../evidence/generalization/README.md).

For a single local transcription of a short interruption, add `--direct-questions` alongside `--question-model` with the Whisper file. Choose either this option or `--cross-check`. Vosk keeps listening for Stop. Direct mode skips the second live Vosk pass for the question. The clip can include up to 500 ms of preceding audio and must fit within four seconds. A weak score, missing score or detected negation sends an otherwise eligible question to manual review. Zipformer supplies no score here and can only offer drafts. Higher-scoring words can still be incorrect.

For editable Parakeet drafts, use `--direct-questions --question-model PATH_TO_PARAKEET_FOLDER` with `sherpa-onnx==2.0.4`. The folder must contain the pinned `encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx` and `tokens.txt`, all verified before loading. Enable the microphone and spoken replies separately, then select **Quiet and draft my question**. An eligible spoken interruption shows **Review wording**. Check or edit the draft and choose **Ask locally** to submit. [Parakeet-TDT v2 INT8 model, CC BY 4.0](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tree/84b478d541cdbf0c296a7ab5f1e20a6f8f998114)

Glide does not bundle or automatically download question models. Each adds CPU and memory cost. They only process short question candidates after an interruption, with microphone and follow-up mode enabled. They cannot approve or execute a task. See the [measured trade-offs](../evidence/transcription/README.md).
