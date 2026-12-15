# Local VLM control review

The live lab can use the existing SmolVLM CPU worker to read a selected button in the disposable Directory app. The driver takes the crop from the lab's current screenshot and sends the worker only that PNG. While the worker runs, the lab keeps sampling the rendered page. A pixel or control-state change invalidates the pending answer. The worker handles one crop at a time and rejects additional requests until that exchange finishes.

The driver requires a unique visible text button and an exact case-insensitive transcription of its requested label before asking for local review. It compares the screenshot and controls again after approval, then uses the lab's existing guarded dispatch. If the page changes or the reviewer declines, the app receives no click. A discarded response requires another attempt.

## Try the interactive review

Use an installed [local VLM worker and model](../vlm/README.md). Run the driver with the Python environment that has the live lab's Playwright and PIL dependencies. The command opens a visible Chromium window and asks for confirmation in the terminal.

```sh
python -m live.vlm --vlm-python /path/to/vlm/python \
  --model-dir /path/to/glide-vlm-model --label Staff
```

For Windows with Microsoft Edge, append `--edge` to either command.

The demo supports **Equipment**, **Staff**, and **Itinerary** in the bundled Directory. Inspect the button, then type its label to approve a single click. Press Enter after dispatch to close the disposable copy.

## Verify in headless Chromium

```sh
python -m live.check_vlm --vlm-python /path/to/vlm/python \
  --model-dir /path/to/glide-vlm-model
```

The check runs real inference on browser crops. It changes only pixels while the first answer is pending, labels an **Equipment** rendering as **Staff** in the DOM, declines a correct answer at review, changes pixels during an approved review, and finally approves a fresh match. It verifies clicks independently in the browser and tests second-request rejection and Stop during inference.

| Linux Chromium check | Response time | Frames captured while waiting | Browser clicks |
| --- | ---: | ---: | --- |
| Pixel change during inference, first request | 6.98 s | 65 | 0 |
| Visible Equipment, DOM label Staff | 2.42 s | 22 | 0 |
| Staff, reviewer declined | 3.99 s | 30 | 0 |
| Staff, pixels changed during review | 2.81 s | 26 | 0 |
| Staff, unchanged and approved | 2.50 s | 24 | 1 Staff |

Response time includes browser sampling, plus model startup on the first request. An earlier run took 21.52 s on the first request and 2.02–2.57 s for subsequent requests. Stop also passed with no click in both runs.

This experiment covers a single English word on a fully visible control in the bundled app. The fixed transcription prompt can misread text or produce text for a blank crop. Changes between samples can escape detection, and a separate animation can invalidate an otherwise unchanged button. Stop prevents pending dispatch and closes the worker when the driver exits. The browser and worker use local files and no personal desktop capture.

## Reusing the most recent transcription

The running worker keeps one crop digest and its transcription. A byte-identical PNG can reuse the answer only within that worker. The controller always checks the current page and requires a fresh approval. A change during review still discarded the cached result in both browsers. [Windows cache check](../evidence/next/vlm-cached-windows.txt) · [Linux cache check](../evidence/next/vlm-cached-linux.txt)

On Windows the checks used CPython 3.14, CPU PyTorch 2.15.0, torchvision 0.29.2 and Transformers 4.57.6 in a separate environment. Use the [model guide](../vlm/README.md) for the pinned weights. The Linux dependency lock targets Linux only. The [panel reader](REVIEW_READER.md) can compare the saved crop with the step caption without issuing an action.
