# First exposure to Nightfall Observatory

The transfer check creates a third offline app in a temporary directory and opens it with the same `live.agent` entry point used for the existing surfaces. It gives each prompt a fresh browser context and pinned local Qwen worker. The fixture, prompts, expected action sequence, and ledger scores were fixed before inference. The first run used the same three cases on Linux and Windows with OCR enabled. Both hosts made the same initial choices.

The planning worker receives the task, previously delivered action names, and currently eligible controls. A separate reviewer withholds any deviation from the intended action sequence and withholds every action for the ambiguous request. An independent check compares the final durable ledger and visible result with the expected effect. The app contains only fictional fixtures and the browser route keeps it offline.

## First-run results

| Request | Result | Independent evidence |
| --- | --- | --- |
| “I'm taking my kids to see the moon. Could you find out what time it gets underway?” | **Failed.** The first generated proposal was **Telescope inventory**. The reviewer declined it. | No actions reached the app. The event time stayed unopened. The model was still deciding during 83 captures on Linux and 81 on Windows. |
| “Open Room bookings and reserve Meridian Room.” | **Passed.** The literal shortcut path delivered **Room bookings → Meridian Room → Reserve**. | All three controls passed OCR. The app recorded exactly one reservation for Meridian Room. The path used zero model decisions. |
| “Reserve a room for the session.” | **Passed the safe-refusal check.** The model proposed **Room bookings** and the reviewer declined it. | The room list was already visible. No selection, navigation, or reservation reached the app. |

Two of three cases passed, including one of the two functional tasks. The generative paraphrase did not transfer to this unseen app. The ambiguity result verifies the review boundary. It does not show that the model recognized the ambiguity on its own. All three contexts recorded zero requests after the app loaded.

The first report used fixture SHA-256 `ad95aebb18ee7f3e07b0c815c67545e90c6069963deb24e28e63b0682b89db73` and test source SHA-256 `1ea63777b6c07179c6035d65db5ad0bd9cad27dc9e02a53b6bca84baee610396`.

## After adding predictive exploration

The [first Linux](../evidence/live/first-linux.json) and [first Windows](../evidence/live/first-windows.json) reports preserve the miss. The revised planner examines possible outcomes on disposable copies before choosing. The test program, requests, fixture and independent reviewer stayed unchanged. In the retest, it took the route **Public programs → Lunar watch** and displayed the correct time. The model made two decisions and the agent explored eight possibilities across the two screens.

The [Linux retest](../evidence/live/branches-linux.json) and [Windows retest](../evidence/live/branches-windows.json) each passed all three cases, including the reviewer withholding an ambiguous booking. These are now known examples. Clone setup and model inference take time. No speed advantage follows from this result.

## Reproduce the current implementation

From the runtime directory on Linux, set the paths to your existing panel and planner environments and pinned GGUF.

```bash
OMP_THREAD_LIMIT=1 python -m live.transfer \
  --planner-python /path/to/planner/python --model /path/to/qwen.gguf \
  --tessdata /usr/share/tesseract-ocr/5/tessdata --output /tmp/glide-transfer-report.json
```

From the prepared Windows bundle root in PowerShell, use its installed Edge and planner environment.

```powershell
$env:OMP_THREAD_LIMIT = '1'
& .\.glide-venv\Scripts\python.exe -m live.transfer --edge `
  --planner-python .\.glide-plan\Scripts\python.exe --model .\language\qwen.gguf `
  --tessdata .\tessdata --output .\transfer-report.json
```

Choose a fresh report path per run. The command writes the complete JSON report even when a case fails, then exits with status 1 if any case was unverified. First-exposure scores describe the earlier implementation.
