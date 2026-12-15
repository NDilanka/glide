# Reviewed offline document workbench

Open the workbench with the existing panel Python environment and a full Chromium or Edge installation. The browser window contains an editable document, three reorderable task cards, and a sample plan. **Review actions** binds that plan to the current document, task order, scroll offset and workspace geometry. Inspect the ordered operations and expected result, then select **Run reviewed actions**. The readback shows the resulting document text, task order and paper scroll offset.

```powershell
.\.glide-venv\Scripts\python.exe -B native\workbench\workbench.py --edge
```

On Linux, use the panel interpreter with Playwright's matching full Chromium browser installed in its browser cache. Omit `--edge`. The normal entry point opens a visible window. The isolated profile and document are discarded on exit.

## English requests

The window opens in English request mode. Enter up to four commands separated by “then” or semicolons. A local parser compiles the whole request before enabling review. An unsupported clause refuses the entire request.

- `Set text to "Agenda for Friday"` replaces the document with the quoted text.
- `Move Done before Draft` reorders two named cards using their current positions.
- `Scroll the document down 100 pixels` scrolls the paper. Use up or down and a distance from 1 to 800.
- `Set text to "Agenda", then move Done before Draft, then scroll down 100 pixels.` combines the operations in one review.

## Expert JSON

Select **Expert JSON** in the plan format menu to edit individual actions and the expected result.

Coordinates are integer CSS pixels from the workspace's upper-left corner. The editor is on the left and the task cards on the right. Dragging one card onto another places the dragged card before the destination when released. To type or use a shortcut, first click inside the editable document.

| Operation | JSON arguments |
| --- | --- |
| `move`, `click` | `"at":[x,y]` |
| `drag` | `"from":[x,y],"to":[x,y]` |
| `scroll` | `"at":[x,y],"dy":118` (negative scrolls upward) |
| `type` | `"text":"Printable text"` |
| `select_all`, `copy`, `paste` | No arguments |

The `expect` object specifies exact `text`, exact `order` (a permutation of Draft, Review and Done), and either `min_scroll` or the target offset `scroll` (within one CSS pixel). The workbench's Alt+Shift+A/C/V shortcuts select document content and copy/paste using a temporary page-local buffer. The adapter does not use the system clipboard. The default pacing is 18 ms between each mouse segment, character, button transition or shortcut. Set `--pace-ms 80` for a slower demonstration.

Stop or Escape invalidates the approval. Losing browser focus or document visibility, resizing the window or receiving unexpected trusted page input also stops a run. A cancelled drag releases its button. A new review is required to resume and any already-delivered changes remain visible. Playwright's browser events are themselves trusted by Chromium. The guard checks input against the pending scoped event; it cannot establish physical device identity or detect activity in other desktop applications. The executable uses a dedicated offline browser context and routes its generated inputs only to this workspace.

## Verify

```powershell
.\.glide-venv\Scripts\python.exe -B native\workbench\workbench.py --edge --verify
```

The verifier operates the review buttons, runs the complete demo, reads the actual contenteditable text, card order and scroll, checks a combined English request and a partial-request refusal, then exercises stale review, replay, interruption while typing and unexpected input during a held drag. On a Linux box without a physical display, use `xvfb-run -a python native/workbench/workbench.py --headed --verify` for a headed test on a disposable X server, or omit `--headed` for the default headless verification. The browser event checks cover the workbench, not system-global input or OS-level physical interruption.

## Input pace and interruption

Choose Slow, Standard or Fast before review. The selected delay applies before each input, including each typed character and intermediate drag position. The status line shows the step number and action as it runs. A pace change invalidates review. The optional command-line flag `--pace-ms` also accepts a starting delay from 0 to 500 ms. Model inference time is independent of this delay. Escape and Stop interrupt the sequence without reversing completed edits.
