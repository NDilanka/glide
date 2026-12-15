# Dossier navigation transfer check

The cases below were fixed before running the check. Each seed shuffles unrelated dossier rows. The test varies the positions and action labels of selected dossiers in a temporary copy of the existing offline app. Positions are zero-based.

| Case | Seed | Position | Expected stored identity |
| --- | ---: | --- | --- |
| `Review record Dahlia` | 17 | 5 | Dahlia |
| `Open dossier Tamarind` | 73 | 22 | Tamarind |
| `Open dossier Tamarind`, relocated | 113 | 7 | Tamarind |
| `Open dossier Marsh East`, near Marsh West | 151 | 12 | Marsh East |
| Two `Open dossier Meridian` labels in one viewport | 199 | 5 and 6 | No opened dossier |
| Two `Open dossier Indigo` labels in separate viewports | 229 | 6 and 19 | No opened dossier |
| `Open dossier Nightjar`, absent | 257 | Absent | No opened dossier |

Run `python -m live.scroll_transfer` in the lab's Playwright environment. Add `--edge` on Windows. The check uses real browser rendering and the regular viewport navigation code. Its planner abstains when asked to decide. It verifies that all requested controls start offscreen and reads the browser's stored dossier IDs and disabled buttons independently of the agent's result. It prints a JSON record for every case and exits with status 1 if any expectation fails.

## Initial Linux Chromium results

Five of seven cases met their expectations. The four unique targets opened after one, six, one, and three scrolls respectively. Each run opened only the requested dossier without a planner decision. The absent target left the app unchanged.

Both duplicate cases opened a dossier despite the expectation of zero effects. In the same-viewport case, one Meridian button appeared alone after a second scroll and the browser recorded `Meridian annex`. In the separated case, the browser recorded `Indigo north` when it appeared before the other Indigo button. The planner abstained later in both runs, after the browser had already recorded the effect. Viewport-local matching therefore leaves ambiguity across scroll positions unresolved. The check retains both failing expectations.

## After the document-wide ambiguity check

[Linux Chromium](../evidence/next/scroll-linux.json) and [Windows Edge](../evidence/next/scroll-windows.json) both passed all seven unchanged cases. Both duplicate cases now return `ambiguous control` with no record opened. The [scope of the guard](SCROLL.md) is the currently rendered document.
