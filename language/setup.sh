#!/usr/bin/env bash
set -euo pipefail
umask 077

die() {
    printf 'Glide setup: %s\n' "$*" >&2
    exit 1
}

usage() {
    cat <<'HELP'
Usage: bash language/setup.sh [--model-file PATH]

Set up the Linux x86-64 CPU panel and print its launch command.
Provide --model-file to use a local copy of the pinned Qwen GGUF (1.1 GB).
Otherwise setup downloads and verifies it. Run setup again to resume.

GLIDE_LANGUAGE_CACHE  Dedicated cache directory (default: $XDG_CACHE_HOME/glide-language or ~/.cache/glide-language)
GLIDE_TESSDATA        Directory containing eng.traineddata (default: auto-detect)
HELP
}

local_model=
case ${1:-} in
    "") ;;
    --help|-h)
        usage
        exit 0
        ;;
    --model-file)
        [[ $# -eq 2 && -r $2 && -f $2 ]] || die "Pass a readable GGUF file to --model-file."
        local_model=$2
        ;;
    *) die "Unknown argument $1. See --help." ;;
esac

[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || die "These wheels require Linux x86-64."
for command in uv cargo python3.12 sha256sum flock; do
    command -v "$command" >/dev/null || die "Missing $command. Install it and retry."
done
python3.12 -c 'import tkinter' || die "Python 3.12 needs Tk (for example, python3-tk on Ubuntu 24.04)."
if ! command -v libreoffice >/dev/null && ! command -v soffice >/dev/null; then
    die "Install LibreOffice Writer and Calc to enable document and spreadsheet creation."
fi

tessdata=${GLIDE_TESSDATA:-}
if [[ -z $tessdata ]]; then
    for candidate in "${TESSDATA_PREFIX:-}" /usr/share/tesseract-ocr/*/tessdata /usr/share/tessdata /usr/local/share/tessdata; do
        if [[ -n $candidate && -r $candidate/eng.traineddata ]]; then
            tessdata=$candidate
            break
        fi
    done
fi
[[ -n $tessdata && -r $tessdata/eng.traineddata ]] ||
    die "Install English Tesseract data (often tesseract-ocr-eng), or set GLIDE_TESSDATA."
tessdata=$(cd -- "$tessdata" && pwd -P)

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
runtime_dir=$(dirname -- "$script_dir")
cache_dir=${GLIDE_LANGUAGE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/glide-language}
mkdir -p -- "$cache_dir"
cache_dir=$(cd -- "$cache_dir" && pwd -P)
exec 9>"$cache_dir/setup.lock"
flock -n 9 || die "Another setup is using $cache_dir."

export UV_CACHE_DIR="$cache_dir/uv"
export PLAYWRIGHT_BROWSERS_PATH="$cache_dir/chromium"
export CARGO_TARGET_DIR="$runtime_dir/target"
panel_python="$cache_dir/panel-env/bin/python"
planner_python="$cache_dir/planner-env/bin/python"
for environment in panel planner; do
    venv="$cache_dir/$environment-env"
    uv --no-config venv --no-project --no-python-downloads --allow-existing --python "$(command -v python3.12)" "$venv" ||
        die "Could not prepare the $environment Python environment."
    uv --no-config pip sync --python "$venv/bin/python" --default-index https://pypi.org/simple \
        --require-hashes --only-binary :all: --strict "$script_dir/requirements-$environment.txt" ||
        die "Could not install the pinned $environment wheels."
done
"$planner_python" -c 'from llama_cpp import Llama, LlamaGrammar' ||
    die "The pinned CPU wheel could not load on this host."
"$panel_python" - "$tessdata" <<'PY' || die "Tesseract could not load the English OCR data."
import sys

import tesserocr

with tesserocr.PyTessBaseAPI(path=sys.argv[1], lang="eng"):
    pass
PY
"$panel_python" -m playwright install --only-shell --no-remove chromium ||
    die "Could not install Playwright Chromium. Check network access and Chromium system libraries."
cargo build --manifest-path "$runtime_dir/Cargo.toml" --release --locked -p glide-core --example browser_loop ||
    die "Could not build the controller. Use a stable Rust toolchain with Edition 2024 support and a system linker."

model_url=https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf
model_sha=6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e
model="$cache_dir/qwen2.5-1.5b-instruct-q4_k_m.gguf"
partial="$model.part"
model_matches() {
    local checksum
    [[ -f $1 ]] || return 1
    checksum=$(sha256sum < "$1") || return 1
    [[ ${checksum%% *} == "$model_sha" ]]
}

if ! model_matches "$model"; then
    if [[ -n $local_model ]]; then
        model_matches "$local_model" || die "The supplied GGUF does not match the pinned SHA-256."
        cp -- "$local_model" "$partial"
    elif ! model_matches "$partial"; then
        command -v curl >/dev/null || die "Install curl or pass --model-file."
        if ! curl --fail --location --proto '=https' --proto-redir '=https' --connect-timeout 20 \
            --retry 2 --continue-at - --output "$partial" "$model_url"; then
            die "Model download interrupted. Run setup again to resume."
        fi
    fi
    if ! model_matches "$partial"; then
        rm -f -- "$partial"
        die "The model download did not match the pinned SHA-256. Run setup again for a fresh download."
    fi
    mv -f -- "$partial" "$model"
fi

output_dir="$cache_dir/artifacts"
mkdir -p -- "$output_dir"
printf '\nLaunch Glide from a Linux desktop session with:\n'
printf '  GLIDE_LANGUAGE_CACHE=%q %q -B %q --tessdata %q\n' "$cache_dir" "$panel_python" "$runtime_dir/glide_launcher.py" "$tessdata"
printf '  PLAYWRIGHT_BROWSERS_PATH=%q OMP_THREAD_LIMIT=1 %q %q --model %q --warm-ocr %q --planner-python %q --output-dir %q\n' \
    "$PLAYWRIGHT_BROWSERS_PATH" "$panel_python" "$script_dir/panel.py" "$model" "$tessdata" "$planner_python" "$output_dir"
