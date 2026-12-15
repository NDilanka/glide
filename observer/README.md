# Find text in a shared window

Run the observer from the runtime folder with the Glide panel Python. On Windows, add `--edge` to use Microsoft Edge. On Linux, set `PLAYWRIGHT_BROWSERS_PATH` to the browser cache printed by language setup and install full Chromium with `python -m playwright install chromium` in the panel environment. The interactive observer needs a headed browser.

```sh
python -m observer.window --tessdata /path/to/tessdata
```

Enter the English words to find, select **Choose window**, and pick one window or tab in the browser prompt. Glide searches the preview for a single exact phrase and outlines a match. Drag a rectangle on the preview to search only that area. Content changing outside the outlined area is excluded from OCR and does not invalidate a stable match inside it. **Scan whole preview** returns to scanning the entire shared surface.

Changing the selection clears the previous highlight. Resizing the preview or the shared window invalidates the selected area and pauses OCR until you select a new area or choose the whole preview. Use **Stop** or **Esc** to stop sharing and clear the preview. Results from an OCR call already in progress are discarded after these changes.

The local preview displays the full surface you selected. Only the pixels in the current scan area are sent to the local Tesseract worker, and Glide saves neither the pixels nor the recognized text. Glide has no action-dispatch controls in this window. The browser prompt supports one window or tab, and Glide rejects whole displays and audio tracks.

The verification command uses a generated browser video stream and Tesseract. It exercises the same scan and selection code without requesting any desktop capture.

```sh
python -m observer.check --tessdata /path/to/tessdata
```

For a separate attended check on Windows, run `python -m observer.attended --attended --edge --tessdata tessdata` from the runtime root. Share only the **Glide test card** window. The reader hides each query, tests an absent phrase and checks the location of three successive matches. It closes the capture after the run. See the [Windows result](../evidence/alpha3/attended-strict-windows.json).
