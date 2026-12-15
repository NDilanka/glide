"""Create the release archives from a reviewed, clean Git commit on Linux."""

import hashlib
import io
import os
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
TRIPLE = "x86_64-pc-windows-gnu"
EXE = "release/examples/browser_loop.exe"
TESS_DATA = Path("/usr/share/tesseract-ocr/5/tessdata/eng.traineddata")
DIST = ROOT / "dist"


def put(archive, name, data):
    info = ZipInfo("Glide/" + name)
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)


def verify(path):
    with ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("Archive integrity check failed")
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("Duplicate archive paths")
        for name in archive.namelist():
            data = archive.read(name)
            if os.fsencode(Path.home()) + b"/" in data:
                raise ValueError(f"Local path in {name}")


def package():
    os.chdir(ROOT)
    for mode in ([], ["--cached"]):
        subprocess.run(["git", "diff", "--quiet", *mode], check=True)
    source = subprocess.check_output(
        ["git", "archive", "--format=zip", "--prefix=Glide/", "HEAD"]
    )
    DIST.mkdir(exist_ok=True)
    files = [
        DIST / "Glide-Source.zip",
        DIST / "Glide-Windows-x64.zip",
        DIST / "glide-launch.mp4",
    ]
    files[0].write_bytes(source)
    verify(files[0])
    env = dict(
        os.environ,
        RUSTFLAGS=f"--remap-path-prefix={Path.home()}=/build -C strip=symbols",
    )
    subprocess.run(
        [
            "cargo",
            "build",
            "--offline",
            "--locked",
            "--release",
            "-p",
            "glide-core",
            "--example",
            "browser_loop",
            "--example",
            "windows_workflow",
            "--target",
            TRIPLE,
        ],
        check=True,
        env=env,
    )
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(["python3", "scripts/third_party.py", temp], check=True)
        with ZipFile(io.BytesIO(source)) as snapshot, ZipFile(files[1], "w") as out:
            for name in snapshot.namelist():
                if not name.endswith("/"):
                    put(out, name.removeprefix("Glide/"), snapshot.read(name))
            put(out, "target/" + EXE, (ROOT / "target" / TRIPLE / EXE).read_bytes())
            supervisor = ROOT / "target" / TRIPLE / "release/examples/windows_workflow.exe"
            put(out, "native/windows_workflow.exe", supervisor.read_bytes())
            put(out, "tessdata/eng.traineddata", TESS_DATA.read_bytes())
            for path in sorted(Path(temp).rglob("*")):
                if path.is_file():
                    put(out, path.relative_to(temp).as_posix(), path.read_bytes())
            files[2].write_bytes(snapshot.read("Glide/evidence/glide-launch.mp4"))
    verify(files[1])
    checks = "".join(
        hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n" for p in files
    )
    (DIST / "SHA256SUMS").write_text(checks, encoding="ascii")
    print(checks, end="")


if __name__ == "__main__":
    package()
