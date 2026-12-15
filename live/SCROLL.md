# Find an offscreen control

In Live lab, choose **Long Directory** and preview **Open dossier Juniper** with **Juniper dossier opened** as the expected text. The directory starts at the top. Glide searches down in overlapping steps until the matching control appears in the viewport. It then proposes opening that dossier.

Review each scroll and the viewport it starts from before choosing **Approve and replay once**. Every scroll moves at most three quarters of the window and ends within the page's bounds. Each step counts toward the action budget and carries its captured position, visible controls and screenshot into replay. Stop cancels pending scrolls. A changed view during approved replay requires another preview.

This navigation supports vertical scrolling of the whole window in offline disposable browser copies. Control discovery uses the newly exposed viewport. A dossier that has yet to come into view remains outside the choices.

Before review and again at dispatch, the browser checks the selected control's action type and label against other rendered, enabled controls in the document. A matching text button on another row makes the selection ambiguous, even when the rows are several screens apart. An icon-only shortcut can share a name with a unique text button. The planner receives no offscreen labels from this check. The check covers rows currently rendered in the document, so it cannot detect a duplicate that the app has yet to load.

## Verify in Chromium or Edge

Run from the repository root in the Playwright environment from [language setup](../language/setup.sh).

```sh
python -m live.check_scroll
python -m live.scroll_transfer
python -m unittest live.test_scroll_ambiguity
```

On Windows, run `windows\Setup-Language.cmd` first, then use installed Edge.

```bat
.glide-venv\Scripts\python.exe -B -m live.check_scroll --edge
.glide-venv\Scripts\python.exe -B -m live.scroll_transfer --edge
```

The check uses the long fixture in a real browser. It verifies movement before the target is visible, the exact Juniper record with no extra dossier opens, planner-free replay consumed once, and refusal when Stop or a changed position prevents dispatch. It requires neither a language model nor OCR data.
