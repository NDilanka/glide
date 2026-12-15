#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=${GLIDE_VLM_PREFIX:-${TMPDIR:-/tmp}/glide-vlm}

export UV_CACHE_DIR="${prefix}-cache"
export HF_HOME="${prefix}-huggingface"
export HF_HUB_DISABLE_TELEMETRY=1

uv venv --allow-existing --no-python-downloads --python 3.12 "${prefix}-venv"
uv pip sync --python "${prefix}-venv/bin/python" --only-binary :all: \
  --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match \
  "$script_dir/requirements.txt"

"${prefix}-venv/bin/python" - "${prefix}-model" <<'PY'
import sys

from huggingface_hub import snapshot_download

snapshot_download(
    "HuggingFaceTB/SmolVLM-256M-Instruct",
    revision="d039ab0d4b9311b617e8ffec1d06c8464364aeb3",
    local_dir=sys.argv[1],
    allow_patterns=["*.json", "merges.txt", "model.safetensors"],
    max_workers=3,
)
PY
