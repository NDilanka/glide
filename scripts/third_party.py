"""Stage third-party notices for the Windows x64 controller and English OCR data."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = "x86_64-pc-windows-gnu"
TESSDATA = Path("/usr/share/tesseract-ocr/5/tessdata/eng.traineddata")
TESSDATA_SHA = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
SYSTEM_LICENSES = Path("/usr/share/common-licenses")
DOCS = Path("/usr/share/doc")
NOTICE_NAME = re.compile(
    r"^(?:LICENSE|LICENCE|NOTICE|COPYING|COPYRIGHT|UNLICENSE)(?:$|[-_.]).*",
    re.IGNORECASE,
)


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_file(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def tree(edges):
    output = command(
        "cargo",
        "tree",
        "--offline",
        "--locked",
        "--package",
        "glide-core",
        "--target",
        TARGET,
        "--edges",
        edges,
        "--prefix",
        "none",
        "--no-dedupe",
        "--format",
        "{p}",
    )
    packages = set()
    for line in output.splitlines():
        match = re.fullmatch(r"(\S+) v(\S+)(?: .*)?", line)
        if match is None:
            raise ValueError("Could not identify a package in the Windows Cargo graph.")
        packages.add((match[1], match[2]))
    return packages


def collect_crates(destination):
    metadata = json.loads(
        command(
            "cargo",
            "metadata",
            "--offline",
            "--locked",
            "--format-version",
            "1",
            "--filter-platform",
            TARGET,
        )
    )
    runtime = tree("normal,no-proc-macro")
    build = tree("normal") - runtime
    packages = {(item["name"], item["version"]): item for item in metadata["packages"]}
    rows = []
    for name, version in sorted(runtime | build):
        package = packages[name, version]
        if package["id"] in metadata["workspace_members"]:
            continue
        source = Path(package["manifest_path"]).parent
        licenses = {
            path.relative_to(source)
            for path in source.iterdir()
            if path.is_file() and NOTICE_NAME.match(path.name)
        }
        if package["license_file"]:
            declared = Path(package["license_file"])
            if declared.is_absolute() or ".." in declared.parts:
                raise ValueError(f"Unexpected license path in {name} {version}.")
            licenses.add(declared)
        if not licenses:
            raise ValueError(
                f"No license text found in the cached source for {name} {version}."
            )
        directory = Path("crates") / f"{name}-{version}"
        for license_file in sorted(licenses):
            copy_file(source / license_file, destination / directory / license_file)
        use = "Runtime" if (name, version) in runtime else "Procedural macro graph"
        spdx = package["license"] or "See included license file"
        rows.append(f"| [{name} {version}]({directory.as_posix()}/) | {spdx} | {use} |")
    return rows


def collect_toolchain(destination):
    rust = Path(command("rustc", "--print", "sysroot")) / "share" / "doc" / "rust"
    library = rust / "COPYRIGHT-library.html"
    notes = [f"- Build toolchain `{command('rustc', '--version')}`."]
    if library.is_file():
        copy_file(library, destination / "rust" / library.name)
        for license_file in sorted((rust / "licenses").glob("*.txt")):
            copy_file(
                license_file, destination / "rust" / "licenses" / license_file.name
            )
        notes.append(
            "- [Rust standard library and bundled dependency notices](rust/COPYRIGHT-library.html)."
        )
    else:
        print(
            "Rust standard library copyright file is unavailable in this sysroot.",
            file=sys.stderr,
        )
        notes.append(
            "- The local Rust sysroot did not contain its standard library copyright file."
        )

    for package in ("mingw-w64-x86-64-dev", "gcc-mingw-w64-base"):
        copyright_file = DOCS / package / "copyright"
        if not copyright_file.is_file():
            print(f"System copyright file unavailable for {package}.", file=sys.stderr)
            notes.append(
                f"- The local system did not identify a copyright file for `{package}`."
            )
            continue
        name = f"{package}-copyright.txt"
        copy_file(copyright_file, destination / "windows-gnu" / name)
        notes.append(f"- [{package} copyright and notices](windows-gnu/{name}).")
        contents = copyright_file.read_text(encoding="utf-8")
        for license_name in sorted(
            set(re.findall(r"/usr/share/common-licenses/([\w.-]+)", contents))
        ):
            license_name = license_name.rstrip(".")
            if (SYSTEM_LICENSES / license_name).is_file():
                copy_file(
                    SYSTEM_LICENSES / license_name,
                    destination / "windows-gnu" / "licenses" / license_name,
                )
    return notes


def collect(destination):
    output = destination / "third-party"
    if output.exists():
        raise ValueError(
            "Use a staging directory without an existing third-party folder."
        )
    if sha256(TESSDATA) != TESSDATA_SHA:
        raise ValueError(
            "The local eng.traineddata does not match the Windows release OCR digest."
        )
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination, prefix=".notices-") as directory:
        stage = Path(directory) / "third-party"
        rows = collect_crates(stage)
        notes = collect_toolchain(stage)
        copy_file(
            DOCS / "tesseract-ocr-eng" / "copyright", stage / "tessdata" / "NOTICE.txt"
        )
        copy_file(SYSTEM_LICENSES / "Apache-2.0", stage / "tessdata" / "LICENSE.txt")
        index = [
            "# Windows release third-party notices",
            "",
            f"Dependency selection for `glide-core` example `browser_loop` on `{TARGET}` from `Cargo.lock`.",
            "The runtime rows come from Cargo’s normal dependency edges with procedural macros excluded.",
            "The remaining rows document the procedural macros and their dependency graph for code generation.",
            "",
            "| Crate | License declared by crate | Use |",
            "| --- | --- | --- |",
            *rows,
            "",
            "## Toolchain and native support",
            "",
            *notes,
            "",
            "## English OCR data",
            "",
            "- `tessdata/eng.traineddata` comes from the `tesseract-ocr-eng` package of",
            "  [Tesseract tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast).",
            f"- SHA-256 `{TESSDATA_SHA}`.",
            "- [Copyright and attribution](tessdata/NOTICE.txt) and [Apache 2.0 terms](tessdata/LICENSE.txt).",
            "",
        ]
        (stage / "INDEX.md").write_text(
            "\n".join(index), encoding="utf-8", newline="\n"
        )
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path, help="release staging directory")
    args = parser.parse_args()
    try:
        collect(args.output_directory)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Could not generate Windows third-party notices. {error}\n")
    print("Wrote third-party/INDEX.md and the accompanying license files.")


if __name__ == "__main__":
    main()
