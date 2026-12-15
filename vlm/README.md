# Local vision-language worker

The worker transcribes a single word from a PNG crop on the CPU using [SmolVLM-256M-Instruct](https://huggingface.co/HuggingFaceTB/SmolVLM-256M-Instruct). On Linux x86-64, setup requires Python 3.12, `uv`, and network access to download the pinned CPU dependencies and model snapshot. Setup puts the virtual environment, model files, and caches under `/tmp` by default. The model snapshot is approximately 494 MiB and uses the Apache 2.0 license.

```sh
bash vlm/setup.sh
prefix=${GLIDE_VLM_PREFIX:-${TMPDIR:-/tmp}/glide-vlm}
"${prefix}-venv/bin/python" vlm/worker.py --model-dir "${prefix}-model"
```

The worker loads local model files in offline mode and stays warm until stdin closes. Send one newline-delimited JSON object for each crop, with `image` containing the base64-encoded PNG. The optional `instruction` field is accepted for caller compatibility. The model sees the crop and a fixed transcription prompt, so the target label is withheld. Each request returns exactly one JSON line on stdout with a `text` or `error` field. The worker strips surrounding quotes and full stops from model output.

In a local run, the model read five synthetic labels and all four labels from a 900 × 600 browser screenshot. The four browser labels were recognized from 96 × 30, 136 × 42, and 206 × 52 crops centered on their buttons. Across the 12 browser crops, wall time had a median of 1.84 s and a maximum of 2.13 s after model load. Peak resident memory was about 1.76 GiB with two Torch threads. A separate run with an isolated network namespace loaded the model and correctly transcribed a browser crop. A blank blue crop elicited `Blue`, so the caller should verify the transcription against the requested label.
