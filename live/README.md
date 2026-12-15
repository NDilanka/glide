# Live lab

Give Glide a task and the text you expect to see when it finishes. Glide explores an offline app, shows the proposed actions and lets you replay them on a fresh copy. Both copies disappear after the run. The lab does not control personal tabs, files, accounts or other desktop windows.

[Review annotations](ANNOTATIONS.md) · [Scroll to offscreen controls](SCROLL.md) · [Changed views](RECOVERY.md) · [Voice Stop](VOICE.md) · [Read a highlighted word](REVIEW_READER.md) · [Local visual model experiment](VLM.md)

## Try it

Use the development source or package. The original alpha.1 ZIP predates this lab. With the [Windows prerequisites](../windows/README.md) installed, run `windows/Setup-Language.cmd` and then `windows/Start-Live-Lab.cmd`. On Linux, complete [language setup](../language/setup.sh) and use the panel and planner interpreters printed by setup.

```sh
export PLAYWRIGHT_BROWSERS_PATH="${GLIDE_LANGUAGE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/glide-language}/chromium"
python -m live.panel --planner-python /path/to/planner/python \
  --model /path/to/qwen.gguf --tessdata /usr/share/tesseract-ocr/5/tessdata
```

| Offline app | Instruction | Expected visible text |
| --- | --- | --- |
| Desktop | Pin the Quartz note | Unpin |
| Desktop | Archive the April invoice in Files | Document moved |
| Desktop | Download Mocha in Browser | Downloaded |
| Directory | Open the area for employees and add member "Rae" to Design | Rae joined Design |

Use **Preview**. Check the sequence and the resulting view, then choose **Approve and replay once**. Stop or Esc cancels pending actions. Editing either text field or changing apps invalidates the preview. The preview itself operates only on temporary copies. The visible-text condition can be weak. For example, seeing “Unpin” alone does not prove which note changed. The qualification suite independently inspects the resulting records.

## How decisions work

1. A browser context loads one bundled HTML file with network access disabled. A rendered control list and PNG describe the view. Exact label matches, singular and plural forms, a small set of synonyms, and quoted values give fast proposals. Controls with ambiguous names are excluded.
2. When labels alone give no strong match, the planner can explore up to six choices on separate disposable copies, replaying up to three earlier actions. It supplies predicted outcomes and current choices to the text model. This is limited to trusted local test apps. Browser isolation here is intended for the bundled fixtures.
3. While the model thinks, a capture loop compares screenshots and control state. A detected change invalidates the proposal even if the view subsequently returns to the original. The capture loop can miss changes between samples. It does not continuously stream video into the model.
4. Just before delivery, Glide checks freshness and verifies the Desktop control with [local OCR](VISION.md). Directory uses visible controls and field values without OCR. The browser compares position, visibility and current state again before activating a control. These experiments use browser actions and a Python controller. The alpha panel's separate simulator workflows use the Rust supervisor.
5. Replay consumes a preview once, verifies the exact ordered control names, state and screenshot hashes, and checks the final state. It does not ask the planner for a new response. Rendering differences can require a fresh preview.

The planner accepts at most 400 characters and attempts up to ten distinct actions. It cannot reliably disambiguate requests, recover from every failure, or complete arbitrary applications. Read the [first exposure and retest](TRANSFER.md) before using the results.

## Verification

Run these in the panel environment from the repository root, adjusting paths. The two model-driven commands also support `--edge` on Windows.

```sh
export GLIDE_TESSDATA=/usr/share/tesseract-ocr/5/tessdata
export OMP_THREAD_LIMIT=1
python -m unittest live.test_policy live.test_vision
python -m live.check --model /path/to/qwen.gguf --planner-python /path/to/planner/python \
  --tessdata "$GLIDE_TESSDATA" --output live-results.json
python -m live.check_panel --model /path/to/qwen.gguf --planner-python /path/to/planner/python \
  --tessdata "$GLIDE_TESSDATA"
```

`live.check` verifies target records, downloaded bytes, an independently stored directory entry, rejection after a visual change, and Stop before dispatch. Its synthetic reviewer permits only the expected next step. `live.check_panel` uses an invisible Tk window and deliberately removes access to the planner for replay.
