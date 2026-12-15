# Third-party software and data

Glide’s original source is covered by the [MIT license](LICENSE). The Windows release includes the Rust `browser_loop.exe` controller and the English Tesseract OCR data. Their upstream notices and license texts are indexed in `third-party/INDEX.md` in the Windows bundle.

## Windows bundle contents

- The controller is built from the locked Cargo workspace for `x86_64-pc-windows-gnu`. The release index identifies the normal Rust dependencies and separately lists the procedural macro graph used in building the executable. It also identifies Rust standard library and Windows GNU toolchain notices from the build environment.
- `tessdata/eng.traineddata` is the English model from the `tesseract-ocr-eng` system package of [Tesseract tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast). It is distributed under Apache 2.0. The bundle retains the package’s copyright notice and the complete license. The release file’s SHA-256 is `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`.

## Separate downloads

- Language setup downloads the Q4_K_M GGUF of Qwen2.5-1.5B-Instruct under Apache 2.0. Setup and the planner verify SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`. [Pinned Qwen model repository](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9).
- The optional Linux vision benchmark can download `HuggingFaceTB/SmolVLM-256M-Instruct` at revision `d039ab0d4b9311b617e8ffec1d06c8464364aeb3` under Apache 2.0. [SmolVLM model card](https://huggingface.co/HuggingFaceTB/SmolVLM-256M-Instruct).
- Setup installs Python dependencies into isolated environments. The Windows setup uses the panel requirements and the separately downloaded llama-cpp-python CPU wheel. Linux setup uses the panel and planner requirements and downloads Chromium for Playwright. The language and vision weights and the Python environments are separate from the Windows bundle. [Windows setup](windows/setup_language.py), [Linux setup](language/setup.sh), [llama-cpp-python v0.3.38](https://github.com/abetlen/llama-cpp-python/releases/tag/v0.3.38).

## Runtime prerequisites

- **Windows 11 x64.** Use Python 3.14 x64 with the Python launcher and Tk and an installed Microsoft Edge. The document action uses an installed, closed copy of Microsoft Word. The spreadsheet action uses an installed WSL distribution with LibreOffice Calc. [Windows setup](windows/README.md).
- **Linux x86-64.** Use Python 3.12 with Tk, `uv`, a Rust toolchain and linker, Chromium’s system libraries, English Tesseract data, and LibreOffice Writer and Calc for document and spreadsheet actions. The X11 browser benchmark uses Xvfb. [Linux language setup](language/setup.sh), [browser benchmark](browser/README.md).

## Reproduce the notices

From the runtime source directory on the Linux Windows-release build host, run `python3 scripts/third_party.py RELEASE_STAGING_DIRECTORY`. The script uses the cached Cargo sources, the selected Rust toolchain, available system copyright files, and the same hash-checked English OCR data as the Windows release. Include the generated `third-party/` directory, this document, and `LICENSE` in the archive.

Build the release executable with `rustc` path remapping for the local workspace and Cargo cache so the executable’s diagnostic strings use public build paths.


## Optional development speech path

The [voice preview](voice/README.md) depends on separately installed Vosk, python-sounddevice, NumPy and their runtime dependencies. The speech model and audio libraries are installed separately and retain their own licenses. The synthetic speech fixtures were generated with the FFmpeg Flite filter using the script in [voice/fixtures](voice/fixtures/generate.sh). They contain no user recordings.

The [optional keyword recognizer and English model](voice/SPOTTER.md) are separate downloads. The [visual model worker](vlm/README.md) uses separately installed model weights and Python dependencies. PDF export relies on installed LibreOffice and the Poppler command-line reader. Neither program is bundled.
