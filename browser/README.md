# Local browser benchmark

This is a controlled download task in a real browser. [The page](queue.html) reveals four titles after a 350 ms loading dialog. Seeds 0–23 permute the rows. The host tells Glide one title. [The Rust controller](../core/examples/browser_loop.rs) receives only RGB pixels and the instruction. The [CPU provider](ground.py) uses Tesseract's English LSTM to find a unique, exact, case-insensitive word with confidence ≥85. Ambiguous matches abstain. The optional [SmolVLM worker](../vlm/README.md) transcribes the proposed crop without the target label. A disagreement vetoes delivery.

The serial arm waits on inference. The continuous arm samples the same full viewport while the worker runs. Both coalesce identical images and use the same snapshot validation and four-second task budget. Both recheck pixels after inference and before a click. Each context permits at most one controller click. Only the scorer reads the page's click history, after the controller stops. It checks the requested title, number and timing of clicks, suggested filename and read-back bytes from the browser's download. Failed tasks score four seconds. Timings include navigation through verification, exclude process startup, and use nearest-rank percentiles. They measure this application and machine only.

## Results from the Linux cloud CPU

All four experiments used Chromium 160.0.8195.19 on disposable displays. The first used browser screenshots and page-scoped pointer events. The next three read the Chromium window and sent XTEST events through X11. The cold LSTM runs start a Tesseract 5.3.4 process per request. The warm run reuses Tesseract 5.5.4 via tesserocr. The model file is the same. Library version, host load, frame cadence and capture path can affect results.

| Trial records | Verified across both arms | Serial p50 / p95 | Continuous p50 / p95 | Continuous faster |
| --- | ---: | ---: | ---: | ---: |
| [Browser LSTM](../evidence/browser-lstm.json) | 48/48 | 947 / 1,213 ms | 1,043 / 1,392 ms | 7/24 pairs |
| [X11 LSTM](../evidence/browser-x11-lstm.json) | 48/48 | 800 / 1,006 ms | 841 / 1,047 ms | 8/24 pairs |
| [X11 warm LSTM](../evidence/browser-x11-warm.json) | 48/48 | 518 / 549 ms | 521 / 556 ms | 10/24 pairs |
| [X11 LSTM with SmolVLM verification](../evidence/browser-x11-vlm.json) | 16/16 | 2,234 / 2,520 ms | 2,307 / 2,553 ms | 0/8 pairs |

All 160 saves had one correct click and no stray clicks. Continuous sampling did not beat serial median latency in these runs. The queue becomes static after reveal. The experiments establish a working local inference and delivery path for legible, single-word targets. They leave arbitrary software, continuous motion, independent VLM localization, physical user takeover and Skydive performance unmeasured. The [native probe](../native/README.md) separately checks own-window behavior. Its [recorded self-test](../evidence/native-xvfb.json) explicitly excludes physical qualification.

## Windows Edge smoke test

The [Windows report](../evidence/browser-edge-windows.json) came from a Windows-native Rust release build and Python 3.14 running Edge 159.0.4402.55 with its own disposable profile. All four tasks passed in each arm, with one correct click and file per trial. Nearest-rank p50 was 1,375 ms serial and 1,680 ms continuous. Serial was faster on all four pairs. This small test demonstrates CPU grounding, the Rust control loop and browser delivery on Windows. It excludes system-wide takeover, arbitrary desktop control, laptop GPU inference and Skydive.

## Reproduce

On Linux x86-64 use Rust, Python 3.12, uv, Xvfb, Tesseract with English data, DejaVu fonts and Chromium's shared library dependencies. From the runtime directory run the following commands. Setup needs the network. The task uses a disposable browser context in offline mode. Close unrelated work before testing on a new system.

```sh
cargo build --release --locked -p glide-core --example browser_loop
uv venv --python 3.12 .browser-env
uv pip sync --python .browser-env/bin/python browser/requirements.txt
PY=.browser-env/bin/python
"$PY" -m playwright install chromium
"$PY" -m unittest discover -s browser
python3 browser/isolated.py "$PY" browser/run.py --headed --execute --output browser.json
python3 browser/isolated.py "$PY" browser/run.py --x11 --execute --output x11.json
python3 browser/isolated.py "$PY" browser/run.py --x11 --warm-ocr /usr/share/tesseract-ocr/5/tessdata --execute --output warm.json
bash vlm/setup.sh
prefix=${GLIDE_VLM_PREFIX:-${TMPDIR:-/tmp}/glide-vlm}
python3 browser/isolated.py "$PY" browser/run.py --x11 --execute --count 8 \
  --vlm "${prefix}-venv/bin/python" "${prefix}-model" --output vlm.json
python3 browser/audit.py evidence/browser*.json
```

Omit `--execute` for preview. Use new output filenames for each run. The [auditor](audit.py) checks the recorded successful local runs, including model agreement, landing coordinates, payloads and paired order. Failed runs still write trial data when the task budget expires. A backend or calibration error aborts the run. The [X11 path](private_x11.py) requires a sibling Xvfb launched by [isolated.py](isolated.py), validates its Unix peer and the focused Chromium process, and refuses unknown window geometry. It calibrates the 900 × 600 viewport before navigation. It cannot target a physical display. The optional [Windows runner](../windows/README.md) uses the page-scoped path in a new Edge profile.

## Skydive comparison still requires an operator

[OpenAI documents Skydive in the Mac desktop app](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac). On a Mac with access, install the browser dependencies and Tesseract and compile the controller. Use a dedicated session containing only the disposable task. Confirm screen-sharing and input permissions personally. Run the following with the actual app build in place of BUILD.

```sh
.browser-env/bin/python browser/run.py --headed --execute --skydive-build BUILD --output comparison.json
```

For each operator-assisted trial, give Skydive the displayed target while the page is blank, then arm the trial. Stop it after that trial before continuing. The host alternates order on the same machine and scores clicks and downloads with the same rules. Operators must record any effects outside the page and discard runs with interventions or mismatched setup. This protocol measures task completion after navigation with a pre-issued instruction. It excludes instruction entry time. The page cannot attest which external actor produced an event. Report operator involvement and access differences. No Mac comparison has been run here.

## Comparing visual grounding providers

The [six offline cases](../evidence/vision-cases/) cover a target on each row, an absent title and a loading dialog. Send only the individual PNG and its corresponding instruction in `prompts.json` to a provider. Keep the evaluator's bounding boxes and previous answers private. No signed-in account pages or personal desktop images are needed. Each response is either `CLICK x y` in image pixels or `NOOP`. Save replies in a JSON object keyed by PNG filename and run the scorer. Scoring never dispatches input.

```sh
python3 browser/vision_cases.py evidence/vision-cases --answers evidence/vision-cases/local-lstm.json
# Generate a fresh set in a new folder with the Playwright environment
.browser-env/bin/python browser/vision_cases.py fresh-cases
```

The local Tesseract run used the task title as the OCR lookup word. It produced four hits and two correct abstentions. This is a small calibration set, separate from the timed browser benchmark. It does not test navigation, tool calling or general desktop performance.
