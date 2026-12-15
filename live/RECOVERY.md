# Live preview recovery

If the visible controls or screenshot change while the planner is deciding, Glide discards the response. If the view changes after review, the approval expires before dispatch. The disposable preview shares two retries across these cases for the entire run. Each retry rebuilds the available choices, includes current visible text in any new planner request, and asks for a fresh review before dispatch. When the preview is still settling before a proposal, each additional observation cycle counts toward the run's overall iteration limit.

Repeated changes display “The preview stopped after repeated view changes.” The failed run provides no approval to replay. An approved replay still stops at its first mismatch and requires a new preview. Stop takes precedence over recovery, including when requested during inference or review.

## Verify in the offline fixtures

From the repository root on Linux, run this with the Playwright environment from [language setup](../language/setup.sh).

```sh
python -m live.check_recovery
```

On Windows, run `windows\Setup-Language.cmd` first, then use Edge from the same checkout.

```bat
.glide-venv\Scripts\python.exe -B -m live.check_recovery --edge
```

The browser renders the bundled Directory fixture while a deterministic planner holds its response. The checks inspect actual browser clicks and the stored member record. They also check persistent pixel changes, a page outside the preview setup, a changed review, replay invalidation, and Stop. This command requires neither a model nor OCR data. All seven checks passed in [Linux Chromium and Windows Edge](../evidence/next/README.md).

Recovery applies to changes captured by the observation loop. Changes that occur and revert between samples can escape detection. Replay compares the full screenshot hash at each approved step. The Directory fixture uses square corners on its native Group selector because Chromium can paint a rounded selector's border differently across captures.
