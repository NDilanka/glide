# Windows x64 prerelease

Download [Glide-Windows-x64.zip](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.2/Glide-Windows-x64.zip) and the accompanying [SHA256SUMS](https://github.com/NDilanka/glide/releases/download/v0.1.0-alpha.2/SHA256SUMS). The Windows build is unsigned. Follow your device's software policies. The source-only archive excludes the compiled controller and OCR data.

## Requirements

- Windows 11 x64, standard Python 3.14 x64 with Tk and the Python launcher, and Microsoft Edge.
- For DOCX, an installed, configured Microsoft Word. Close Word before invoking that action. If an instance is already running the adapter declines the operation.
- For XLSX and PDF, an existing default Windows Subsystem for Linux distribution with Python 3 and LibreOffice Calc. PDF export also requires Poppler’s `pdftotext` in that distribution. The launcher does not install WSL or Office.
- Setup downloads a 1.1 GB model plus Python packages. Keep several GB free. No administrator access, GPU inference, or service installation is required by Glide.

## Install and run

1. Check the archive hash with `Get-FileHash .\Glide-Windows-x64.zip -Algorithm SHA256` in PowerShell. Compare it with the published checksum, then extract the ZIP into a new writable folder.
2. Open the extracted **Glide** folder. Run **windows → Setup-Language.cmd**. Model downloads can resume if interrupted. Two Python environments are created inside the folder. Existing model files must match the expected SHA-256.
3. Open **windows → Start-Glide-Preview.cmd** and choose **Open reviewed workflows**. Try “Pin Coral” or “Create a document containing ‘The meeting starts at noon.’” Inspect the plan before running it. Press Stop or Escape while Glide is focused to cancel remaining work. The language panel saves approved documents to a new subfolder of **Results**.
4. From a command prompt in the Glide folder, `windows\Setup-Language.cmd --check-only` verifies installed Python imports, required bundle files and the model hash. It does not start Word or Calc. Save any documents you want to keep before deleting the folder to uninstall.

The simulation uses its own offline Edge context. Nothing is typed into your regular browser or desktop. Word runs through a hidden COM instance, and Calc converts a generated local sheet in an isolated WSL profile. Network and metadata settings for those applications are independent. The model can misunderstand the request. Always review the exact parameters.

## Download practice

Open [Start-Download-Practice.cmd](Start-Download-Practice.cmd) in the extracted **Glide → windows** folder to try the typed moving download queue. This practice uses Microsoft Edge and an existing Python 3.10 or newer with Playwright. It can use your activated Python environment, an existing Glide runtime, or an installed Python found on your machine.

Type **Save the weather report**, review the filename and temporary destination, then choose **Save file**. Closing the practice window removes its saved samples.

To verify the file workflows, open [Check-Local-Files.cmd](Check-Local-Files.cmd) in the same folder. It uses the same Python, Playwright and Edge prerequisites. The six offline checks use generated files in temporary folders and cover saving, pointer cancellation, DOCX export, pause and resume, following a moving highlight, and reviewed copying of selected samples. The window shows the result and waits for a key before closing.

To copy files you select, open [Choose-Local-Files.cmd](Choose-Local-Files.cmd). It uses Microsoft Edge and an existing Python 3.10 or newer with both Tk and Playwright. Choose the individual originals in the Windows file picker, then choose an existing local destination folder. In Edge, review and approve each copy you want to save.

Choose 1 to 12 distinct local UTF-8 `.txt` or `.md` files, each 1 byte to 256 KiB. Use unique names with letters, numbers, spaces, hyphens or underscores before the extension. Glide refuses network paths, linked files or folders, duplicate selections, and files with unsupported names, extensions, encodings or sizes.

## Optional features

Use **Open live lab** in the [launcher](../LAUNCHER.md) for preview and replay. Follow [voice setup](../voice/SETUP.md) for the optional microphone. The [visual model](../live/REVIEW_READER.md) requires its own interpreter and model directory. The [Rust-supervised Windows test](../native/WINDOWS_SUPERVISOR.md) uses disposable WPF windows.

## Extra demos

After setup, `windows\Open-Glide.cmd` opens the interactive Desktop lab with screenshot previews and fixed example tasks. `windows\Run-Desktop.cmd` installs the lab-only Python environment if needed. `windows\Run-Glide.cmd` runs the separate eight-trial visible download queue and writes a synthetic JSON report. The lab and queue demos do not need the language model.

The following commands reproduce the desktop and interruption trials in temporary Edge contexts. Use unused output names.

```bat
.glide-venv\Scripts\python.exe sim\trials.py --edge --execute --warm-ocr tessdata --output desktop.json
.glide-venv\Scripts\python.exe sim\audit.py desktop.json
.glide-venv\Scripts\python.exe sim\interruptions.py --edge --repeat 5 --warm-ocr tessdata --output interruptions.json
.glide-venv\Scripts\python.exe sim\check_worker.py --edge --warm-ocr tessdata
```

For the language suite see [evaluation](../eval/README.md). The published Windows executable is a GNU cross-build. Results in this repository used a Windows-native build of the controller. Build from source with `cargo build --locked --release -p glide-core --example browser_loop` and use the qualified English OCR file specified in [third-party notices](../THIRD_PARTY.md).
