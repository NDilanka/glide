# Moving download queue

Try selecting one file while its position changes. **Practice downloads** contains six generated text files. The browser downloads a file into a private area. Glide checks that delivery before it can appear in the destination. **Choose files…** copies files you select on this computer. Neither mode opens a personal browser profile or scans the system Downloads folder.

## Try it

Open **Practice downloads** in the [preview launcher](../../LAUNCHER.md), or run the command below from the runtime root in a Python environment with Playwright and Chromium. Use `--edge` for an installed Edge on Windows. The typed demo needs no planner, model, OCR or API key.

```sh
python -B -m sim.downloads.driver
```

1. Select **Reports**. Type “Save Music, actually Weather” and choose **Review file**.
2. Confirm that Weather stays selected when rows move. Confirm the destination and filename. The default keyboard focus is **Stop**. Shift+Tab moves to **Save weather.txt**.
3. Approve once. While the window says it is preparing a copy, press Escape or change the request. Try “Download Calendar”. Only a fresh approval can save the replacement.
4. Wait for **Saved and verified**. The launcher uses temporary Inbox and Reports folders. The files disappear when you close the practice window normally.
5. Choose **Make a document** or type “Turn it into a document” and select **Review file**. Check the title, body and destination. Approve the new DOCX separately. The source stays in place.

On Windows, you can also open [Start-Download-Practice.cmd](../../windows/Start-Download-Practice.cmd) with an existing Python, Playwright and Edge installation. It opens the typed practice without installing software.

While the file is being prepared, press **F8** in this window or choose **Pause save**. Glide discards the pending transfer. **Review paused file** checks the choice again and requires another **Save**. Changing the file or destination, pressing Stop or leaving the window can discard the paused choice. F8 applies to the initial file save. Use Stop to cancel document preparation.

For pointer takeover, tick **Cancel a pending save when I move the mouse on this page**. You can still move to Save. Once you approve, moving the mouse inside the page cancels preparation. This setting starts off and only applies during the cancellable part of the transfer.

To keep a sample, start with `--folder PATH_TO_EXISTING_DIRECTORY`. Check the displayed path before saving. The folder must allow creation of new files and hard links. A conflict, unsupported filesystem or changed destination can prevent saving. Existing files are never overwritten. Use a dedicated test directory.

The follow-up uses an isolated LibreOffice Writer process when available on Linux. Elsewhere it uses Glide’s built-in DOCX writer. Pass `--portable-documents` to select the built-in writer explicitly. Both paths verify the heading and body before publishing. Only a currently verified practice sample in the same destination is eligible. A changed or replaced source invalidates the follow-up.

## Copy selected local files

Open **Choose files…** or [Choose-Local-Files.cmd](../../windows/Choose-Local-Files.cmd) on Windows with Python, Tk, Playwright and Edge installed. Choose the exact originals, then an existing local destination. Select **Review** beside a file or type “Save Field notes”. Check the full filename and destination and choose **Save**. The copies remain after closing the window.

Use one of these commands from the runtime root to open the picker or supply individual paths. Omit `--folder` with `--source-file` only for a temporary rehearsal.

```sh
python -B -m sim.downloads.driver --choose-files
python -B -m sim.downloads.driver --source-file "Field-notes.md" --source-file "Trip log.txt" --folder "Reports"
```

Select 1–12 nonempty UTF-8 text or Markdown files up to 256 KiB each. Use a single extension, `.txt` or `.md`. Start the name with a letter or digit. Letters, numbers, spaces, underscores and hyphens work. Labels must be distinct after case, spacing, underscore and hyphen normalization. Links, reparse points, multiple names for the same file, ambiguous selections and several special path forms are refused. Use a local folder you control.

Python reads the selected originals to check their contents and identity. The browser sees filenames, display labels, sizes, destination labels and opaque identifiers. Voice recognition uses the display names. File contents stay out of both. Original content is checked again during saving. A change can require choosing the files again. Document conversion is disabled for these originals.

For names such as “Do Not Distribute.txt”, use the row’s **Review** button. The language parser can treat the words as a cancellation. If a display name exceeds 160 characters, the window offers typed and row selection and leaves the microphone off for the whole list.

## Voice and corrections

Install the [local voice dependencies](../../voice/SETUP.md) and provide both models. You can also use the launcher's `--voice-web` option.

The [additional local review model](../../duplex/PAIRED_REVIEW.md) is optional. Enable it with `--review-parakeet DIRECTORY`.

```sh
python -B -m sim.downloads.driver --speech-model "$VOSK" --question-model "$WHISPER"
```

Choose **Choose by voice** and enable the microphone locally. Wait for **Listening**. Say “Show the weather, actually the calendar”. Voice selects a document for review. Use **Save** to approve. For a single request in steady noise, **More time for pauses** can add 600 ms. It can merge separate requests. For longer pauses, select **Wait for Done speaking** before starting. Finish within 18 seconds. A timeout cancels the request. Recognition can miss words, so verify the filename or type the name if needed.

## What a save authorizes

- Only one uniquely named, visible file can be selected. The folder comes from the control in the window. Instructions that name multiple files, request other actions or try to choose a folder in text are declined.
- Moving the same row preserves the review. Losing, replacing or altering that row, changing the request, losing focus, or reaching the 45-second review limit invalidates it. A replacement has its own button and approval.
- A browser delivery must belong to the current request. The [supervisor](supervisor.py) checks the filename, length, SHA-256, current row and destination identity. The browser cannot select a path. Generated files are limited to 256 KiB.
- During the two-second preparation interval after dispatch, Stop, Escape or new input in the panel can cancel the transfer. When the UI says **Saving the verified file**, the final check has begun and cancellation is closed. Stop cannot undo a completed save. Pointer movement outside this panel does not cancel it.
- POSIX systems hold a directory descriptor. Windows opens the directory without sharing deletion during publication, using [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew). A temporary file in that directory is linked under its final name in one step. A crash could leave a temporary file. Use a local directory you control.

The browser runs only bundled code. This panel does not authorize downloads in the separate Local web app panel or control arbitrary websites.

## Reproduce the checks

Run from the runtime root. The browser checks use temporary folders and generated input. The voice checks and optional recording need FFmpeg with Flite support and both local speech models. The recording uses generated audio.

```sh
python -B -S eval/check_review_host.py --group files
python -B -m unittest discover -s sim/downloads -t .
python -B -m sim.downloads.check
python -B -m sim.downloads.check_pointer
python -B -m sim.downloads.check_pause --portable
python -B -m sim.downloads.check_document --portable
python -B -m sim.downloads.check_selected
python -B -m sim.downloads.check_selected_voice --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m sim.downloads.check_voice --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m sim.downloads.record --speech-model "$VOSK" --question-model "$WHISPER" --output demo.mp4
python -B -S eval/audit_downloads.py
```

See the [observations and limitations](../../evidence/review/README.md). The voice check extends the preparation interval to 3.5 seconds to reliably inject a correction after the first delivery.
