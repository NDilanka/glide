"""Install optional local speech into an existing Glide panel environment."""

import argparse
import hashlib
import http.client
import importlib.metadata
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = "https://pypi.org/simple"
WINDOWS_DEVICE = re.compile(
    r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.IGNORECASE
)


@dataclass(frozen=True)
class Model:
    name: str
    suffix: str
    url: str
    size: int
    sha256: str
    extracted_size: int
    extracted_sha256: str


VOSK = Model(
    "vosk-model-small-en-us-0.15",
    ".zip",
    "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
    41_205_931,
    "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498",
    70_898_967,
    "b42e54229873c6a3a59875cefb7fafa2d8a7d5aeabbaa82b7572fa897e0fb19b",
)
KEYWORD = Model(
    "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01",
    ".tar.bz2",
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
    "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
    17_626_723,
    "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a",
    20_126_636,
    "0bc70573d9ab25cd1158def85eb4e5b9b1ed96e594f5139fe3f2a8250cc62909",
)


def download(model, archive):
    print(f"Downloading {model.name}", flush=True)
    digest = hashlib.sha256()
    size = 0
    with (
        urllib.request.urlopen(model.url, timeout=45) as response,
        archive.open("xb") as file,
    ):
        while chunk := response.read(1024**2):
            size += len(chunk)
            if size > model.size:
                raise ValueError(f"{model.name} exceeded its expected download size.")
            digest.update(chunk)
            file.write(chunk)
    if size != model.size or digest.hexdigest() != model.sha256:
        raise ValueError(f"{model.name} failed SHA-256 verification.")


def member_path(destination, name):
    parts = name.rstrip("/").split("/")
    if parts[0] != destination.name or any(
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
        or part.endswith(".")
        or WINDOWS_DEVICE.match(part)
        for part in parts
    ):
        raise ValueError(f"Unexpected model archive path {name!r}.")
    return destination.joinpath(*parts[1:])


def copy_member(source, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with source, path.open("xb") as file:
        shutil.copyfileobj(source, file)


def extract(model, archive, destination):
    if model.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                kind = stat.S_IFMT(member.external_attr >> 16)
                path = member_path(destination, member.filename)
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise ValueError("The voice ZIP contains a non-regular member.")
                if member.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    copy_member(bundle.open(member), path)
    else:
        with tarfile.open(archive, "r:bz2") as bundle:
            for member in bundle:
                path = member_path(destination, member.name)
                if member.isdir():
                    path.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    copy_member(bundle.extractfile(member), path)
                else:
                    raise ValueError("The keyword TAR contains a non-regular member.")


def verify_installed(model, destination):
    if (
        destination.is_symlink()
        or destination.is_junction()
        or not destination.is_dir()
    ):
        raise ValueError(f"Expected a regular model directory at {destination}.")
    files = []
    size = 0
    mismatch = f"Installed model failed SHA-256 verification: {destination}"
    for parent, folders, names in destination.walk(follow_symlinks=False):
        for name in folders:
            folder = parent / name
            if folder.is_symlink() or folder.is_junction():
                raise ValueError(mismatch)
        for name in names:
            path = parent / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or path.is_junction():
                raise ValueError(mismatch)
            size += info.st_size
            if size > model.extracted_size:
                raise ValueError(mismatch)
            files.append((path.relative_to(destination).as_posix(), path))
    if size != model.extracted_size:
        raise ValueError(mismatch)
    # Canonical manifest of relative names and their SHA-256 file digests.
    digest = hashlib.sha256()
    for relative, path in sorted(files):
        digest.update(relative.encode("utf-8") + b"\0")
        with path.open("rb") as file:
            digest.update(hashlib.file_digest(file, "sha256").digest())
    if digest.hexdigest() != model.extracted_sha256:
        raise ValueError(mismatch)


def install_packages(scratch, keyword, keyword_only):
    if os.name == "nt" or importlib.util.find_spec("pip") is not None:
        command = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "--no-cache-dir",
            "install",
            "--index-url",
            INDEX,
            "--no-compile",
            "--no-input",
        ]
    else:
        uv = shutil.which("uv")
        if uv is None:
            raise ValueError("Install uv as required by the Linux language setup.")
        command = [
            uv,
            "--no-config",
            "--no-cache",
            "pip",
            "install",
            "--python",
            sys.executable,
            "--default-index",
            INDEX,
            "--link-mode",
            "copy",
        ]
    constraints = scratch / "installed.txt"
    installed = sorted(
        f"{dist.metadata['Name']}=={dist.version}"
        for dist in importlib.metadata.distributions()
        if dist.metadata["Name"]
    )
    if installed:
        constraints.write_text("\n".join(installed), encoding="utf-8")
        command.extend(["--constraint", str(constraints)])
    if not keyword_only:
        command.extend(["-r", str(ROOT / "voice" / "requirements.txt")])
    if keyword:
        command.extend(["sherpa-onnx==2.0.4", "numpy>=2.3.3,<3"])
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("PIP_", "UV_"))
    }
    env.update(
        TEMP=str(scratch),
        TMP=str(scratch),
        TMPDIR=str(scratch),
        PIP_CONFIG_FILE=os.devnull,
    )
    subprocess.run(command, env=env, cwd=scratch, check=True)


def install(models, directory, keyword_only, *, repair=False):
    if repair:
        for model in models:
            verify_installed(model, directory / model.name)
    output = []
    try:
        with tempfile.TemporaryDirectory(prefix=".glide-voice-", dir=directory) as temp:
            scratch = Path(temp)
            if not repair:
                for model in models:
                    archive = scratch / (model.name + model.suffix)
                    download(model, archive)
                    destination = directory / model.name
                    destination.mkdir(mode=0o700)
                    output.append(destination)
                    extract(model, archive, destination)
            install_packages(scratch, KEYWORD in models, keyword_only)
    except BaseException:
        for destination in reversed(output):
            shutil.rmtree(destination)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--install", action="store_true", help="download and install")
    action.add_argument(
        "--repair-deps",
        action="store_true",
        help="verify existing model folders and restore their Python packages",
    )
    action.add_argument(
        "--dry-run", action="store_true", help="show the plan (default)"
    )
    model = parser.add_mutually_exclusive_group()
    model.add_argument(
        "--keyword", action="store_true", help="include the optional keyword model"
    )
    model.add_argument(
        "--keyword-only",
        action="store_true",
        help="add the keyword model to an existing speech setup",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=ROOT,
        help="existing parent folder for model directories",
    )
    args = parser.parse_args(argv)
    models = (
        (KEYWORD,)
        if args.keyword_only
        else (VOSK, KEYWORD)
        if args.keyword
        else (VOSK,)
    )
    try:
        if sys.prefix == sys.base_prefix:
            raise ValueError(
                "Run this script with the Python from your existing Glide panel environment."
            )
        directory = args.models_dir.resolve(strict=True)
        if not directory.is_dir():
            raise ValueError("Choose an existing directory for the model folders.")
        for item in models:
            destination = directory / item.name
            if not args.repair_deps and os.path.lexists(destination):
                raise ValueError(f"Model destination already exists: {destination}")
        print(f"Panel environment: {sys.prefix}", flush=True)
        for item in models:
            print(f"Model destination: {directory / item.name}", flush=True)
        if not (args.install or args.repair_deps):
            print("Dry run. Use --install to download models and add speech packages.")
            return 0
        install(models, directory, args.keyword_only, repair=args.repair_deps)
        print("Voice setup complete. See voice/SETUP.md for launch options.")
        return 0
    except KeyboardInterrupt:
        print("Voice setup stopped.", file=sys.stderr)
        return 1
    except (
        OSError,
        ValueError,
        subprocess.CalledProcessError,
        http.client.HTTPException,
        zipfile.BadZipFile,
        tarfile.TarError,
    ) as error:
        print(f"Voice setup failed. {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
