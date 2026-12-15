# Review preview steps

Select **Preview** in the [live lab](README.md). The review opens at the first action with an outline around the control Glide used in the disposable app. The caption names the action, including the text entered or option selected. Select **Next** to see each step in order and then the resulting screen. **Previous** returns to earlier steps. A scroll step shows the viewport before scrolling.

The lab saves each review frame in memory from the screenshots it already takes before delivery. The outline is drawn on the lab canvas. Replay checks the original screenshot and control-state hashes on a fresh disposable copy. Editing the task or beginning replay clears the review.

Run the invisible review check from the runtime directory. Add `--edge` on Windows or prefix the command with `xvfb-run -a` on Linux without a display.

```sh
python -m live.check_annotations --planner-python /path/to/planner/python \
  --model /path/to/qwen.gguf --tessdata /path/to/tessdata
```

The check compares the click, text-entry and selection outlines with the controls used in the browser. It verifies that the displayed frames retain their original hashes and that replay still succeeds after review.
