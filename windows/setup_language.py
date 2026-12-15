"""Prepare the local CPU-only Glide language bundle on Windows x64."""

import argparse
import hashlib
import http.client
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "windows" / "requirements.txt"
PANEL_PYTHON = ROOT / ".glide-venv" / "Scripts" / "python.exe"
PLANNER_PYTHON = ROOT / ".glide-plan" / "Scripts" / "python.exe"
MODEL = ROOT / "language" / "qwen.gguf"
MODEL_SIZE = 1_117_320_736
MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
MODEL_URL = (
    "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/"
    "91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf"
)
WHEEL_NAME = "llama_cpp_python-0.3.38-py3-none-win_amd64.whl"
WHEEL_SHA = "8c6a06b7128cd9dff06e9c3d918e6a7a7f95b39554a1bec12e84537df9a4bdf4"
WHEEL_URL = (
    "https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.38/"
    + WHEEL_NAME
)
CHUNK_SIZE = 1024**2
VENV_CHECK = (
    "import sys, sysconfig; assert sys.prefix != sys.base_prefix; "
    "assert sys.version_info[:2] == (3, 14); "
    "assert sysconfig.get_platform() == 'win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED'); "
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_model():
    if not MODEL.is_file():
        raise ValueError(
            f"Model is missing at {MODEL.relative_to(ROOT)}. Run setup first."
        )
    if MODEL.stat().st_size != MODEL_SIZE or digest(MODEL) != MODEL_SHA:
        raise ValueError(
            f"Model failed verification. Move {MODEL.relative_to(ROOT)} and rerun setup."
        )


def download_model():
    if MODEL.exists():
        check_model()
        return
    partial = MODEL.with_suffix(".gguf.part")
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > MODEL_SIZE:
        raise ValueError(
            f"Partial model is too large. Move {partial.relative_to(ROOT)} and rerun setup."
        )
    if offset < MODEL_SIZE:
        print(f"Downloading the 1.1 GB model from byte {offset:,}.", flush=True)
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(MODEL_URL, headers=headers)
        with urllib.request.urlopen(request, timeout=45) as response:
            if response.status == 200:
                offset = 0
            elif response.status == 206:
                match = re.fullmatch(
                    r"bytes (\d+)-(\d+)/(\d+)",
                    response.headers.get("Content-Range", ""),
                )
                if (
                    match is None
                    or int(match[1]) != offset
                    or int(match[2]) != MODEL_SIZE - 1
                    or int(match[3]) != MODEL_SIZE
                ):
                    raise ValueError(
                        "The model server returned an unexpected byte range."
                    )
            else:
                raise ValueError(f"The model server returned HTTP {response.status}.")
            length = response.headers.get("Content-Length")
            if length is not None and int(length) != MODEL_SIZE - offset:
                raise ValueError(
                    "The model server returned an unexpected download size."
                )
            downloaded = offset
            next_update = offset + 64 * CHUNK_SIZE
            with partial.open("ab" if offset else "wb") as stream:
                while chunk := response.read(CHUNK_SIZE):
                    downloaded += len(chunk)
                    if downloaded > MODEL_SIZE:
                        raise ValueError(
                            "The model download exceeded its expected size."
                        )
                    stream.write(chunk)
                    if downloaded >= next_update:
                        print(
                            f"Model download {downloaded / MODEL_SIZE:.0%} complete.",
                            flush=True,
                        )
                        next_update += 64 * CHUNK_SIZE
            if downloaded != MODEL_SIZE:
                raise ValueError(
                    "The model download ended early. Rerun setup to resume it."
                )
    if digest(partial) != MODEL_SHA:
        partial.unlink()
        raise ValueError(
            "The model failed SHA-256 verification. Rerun setup to download it again."
        )
    partial.rename(MODEL)


def run(command, env=None):
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def ensure_environment(python, env):
    if not python.is_file():
        run([sys.executable, "-I", "-m", "venv", str(python.parents[1])], env)
    run([str(python), "-I", "-B", "-c", VENV_CHECK], env)


def verify_environments():
    for python, imports in (
        (PANEL_PYTHON, "import tkinter, greenlet, PIL, playwright, tesserocr"),
        (PLANNER_PYTHON, "import llama_cpp; assert llama_cpp.__version__ == '0.3.38'"),
    ):
        if not python.is_file():
            raise ValueError(f"{python.relative_to(ROOT)} is missing. Run setup first.")
        run([str(python), "-I", "-B", "-c", VENV_CHECK + imports])


def check_bundle():
    for path in (
        REQUIREMENTS,
        ROOT / "language" / "panel.py",
        ROOT / "target" / "release" / "examples" / "browser_loop.exe",
        ROOT / "tessdata" / "eng.traineddata",
    ):
        if not path.is_file():
            raise ValueError(
                f"The bundle is missing {path.relative_to(ROOT)}. Extract the full bundle."
            )


def install():
    pip_args = [
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "--no-cache-dir",
        "install",
        "--only-binary=:all:",
        "--index-url",
        "https://pypi.org/simple",
    ]
    with tempfile.TemporaryDirectory(prefix=".glide-setup-", dir=ROOT) as scratch:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("PIP_")
        }
        env.update(
            TEMP=scratch, TMP=scratch, TMPDIR=scratch, PIP_CONFIG_FILE=os.devnull
        )
        print("Installing the panel dependencies.", flush=True)
        ensure_environment(PANEL_PYTHON, env)
        run(
            [str(PANEL_PYTHON), *pip_args, "--require-hashes", "-r", str(REQUIREMENTS)],
            env,
        )
        print("Installing the CPU planner wheel.", flush=True)
        ensure_environment(PLANNER_PYTHON, env)
        wheel = Path(scratch) / WHEEL_NAME
        with (
            urllib.request.urlopen(WHEEL_URL, timeout=45) as response,
            wheel.open("xb") as output,
        ):
            shutil.copyfileobj(response, output)
        if digest(wheel) != WHEEL_SHA:
            raise ValueError("The CPU planner wheel failed SHA-256 verification.")
        run([str(PLANNER_PYTHON), *pip_args, str(wheel)], env)
    download_model()


def install_once():
    import msvcrt

    venv = PANEL_PYTHON.parents[1]
    venv.mkdir(exist_ok=True)
    with (venv / "setup.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise ValueError("Another Glide setup is already running.") from error
        install()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="verify files without installing or downloading",
    )
    args = parser.parse_args()
    try:
        if (
            sys.platform != "win32"
            or sysconfig.get_platform() != "win-amd64"
            or sys.version_info[:2] != (3, 14)
            or sysconfig.get_config_var("Py_GIL_DISABLED")
        ):
            raise ValueError(
                "Setup requires Windows x64 Python 3.14 from the Python launcher."
            )
        check_bundle()
        if not args.check_only:
            install_once()
        verify_environments()
        check_model()
    except KeyboardInterrupt:
        print(
            "Setup stopped. Rerun it to resume a partial model download.",
            file=sys.stderr,
        )
        return 1
    except (
        OSError,
        ValueError,
        subprocess.CalledProcessError,
        http.client.HTTPException,
    ) as error:
        print(f"Glide setup failed. {error}", file=sys.stderr)
        return 1
    print("Glide language setup verified. Open windows\\Start-Language.cmd to launch.")
    print(
        "Browser actions use Microsoft Edge. Documents need Microsoft Word installed and closed."
    )
    print(
        "Spreadsheet actions need LibreOffice Calc installed in Windows Subsystem for Linux."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
