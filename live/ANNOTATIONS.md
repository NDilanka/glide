# Review preview steps

Select **Preview** in the [live lab](README.md). The review opens at the first action with an outline around the control Glide used in the disposable app. The caption names the action, including the text entered or option selected. Select **Next** to see each step in order and then the resulting screen. **Previous** returns to earlier steps. A scroll step shows the viewport before scrolling.

The lab saves each review frame in memory from the screenshots it already takes before delivery. The outline is drawn on the lab canvas. Replay checks the original screenshot and control-state hashes on a fresh disposable copy. Editing the task or beginning replay clears the review.

Run the invisible review check from the runtime directory. Add `--edge` on Windows or prefix the command with `xvfb-run -a` on Linux without a display.

```sh
python -m live.check_annotations --planner-python /path/to/planner/python \
  --model /path/to/qwen.gguf --tessdata /path/to/tessdata
```

The check compares the click, text-entry and selection outlines with the controls used in the browser. It verifies that the displayed frames retain their original hashes and that replay still succeeds after review.

## Mark up the current review step

Use **Annotate step** below the preview. Type a request, or choose an example from the dropdown, then press Enter or **Apply**. “That” refers to the control highlighted on the displayed step.

| Request | Effect |
| --- | --- |
| `Circle that` | Draw a circle around the highlighted control. |
| `Point an arrow at that` | Point an arrow to the control's edge. |
| `Note: Confirm the team with Rae` | Add a note on the review canvas. |
| `Make a checklist: verify Staff; confirm Design` | Add a checklist with one to five items. |
| `Check item 2`, `uncheck item 2` | Update the latest checklist on this step. |
| `Draw ink` | Drag on the preview to draw one stroke. Release to return to normal pointer handling. |
| `Remove the arrow`, `remove last annotation` | Remove the latest matching mark, or the most recent mark of any kind. |
| `Dismiss annotations` | Remove this step's marks. The **Dismiss** button does the same. |

Changing steps hides the previous step's marks and cancels unfinished strokes. Returning to a step restores its completed marks. Scroll steps can carry notes, checklists and ink. A circle or arrow needs a highlighted target. Editing the task, starting a new preview, or beginning replay clears all markup.

The annotation layer lives on the Tk review canvas. Passive marks let other canvas handlers receive pointer events. The explicit ink tool captures its drawing gesture. The browser sees the original page, and verification and local visual reading use the original screenshot bytes. This feature covers disposable preview screenshots; physical desktop overlays are a separate capability.

### Verify markup and replay

From the runtime root on Linux, use the same panel environment and planner as for the annotation check above.

```sh
xvfb-run -a python -m live.check_review_markup --model /path/to/qwen.gguf \
  --planner-python /path/to/planner/python --tessdata /path/to/tessdata
```

On a Windows installation with Edge and local Live Lab setup completed, run the following command from the runtime root in PowerShell.

```powershell
.\.glide-venv\Scripts\python.exe -B -m live.check_review_markup --edge --model language\qwen.gguf --planner-python .glide-plan\Scripts\python.exe --tessdata tessdata
```

The check opens disposable Directory and Long Directory previews. It exercises direct requests, drawing, per-step dismissal, navigation and replay, and compares the stored pre-action screenshot hashes with the original plan. It verifies that a scroll frame rejects “circle that” and that editing the task removes its note and revokes approval.
