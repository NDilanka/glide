# Glide Desktop lab

[Vale](desktop.html) is an offline desktop with movable windows, a dock, files, notes and a mock browser. Open the HTML to explore it manually. The [control panel](panel.py) lets Glide operate a fresh instance. See the [recording](../evidence/desktop-demo.webm) and [panel screenshot](../evidence/desktop-panel.png). The recording deliberately pauses and draws a ring after each action. Timing results come from unrecorded runs.

## Try it

Windows users can follow the [CPU launcher instructions](../windows/README.md). On Linux, follow the [browser setup](../browser/README.md#reproduce) through Chromium installation, with Tk installed. Run these commands from the runtime directory.

```sh
PY=.browser-env/bin/python
TESS=/usr/share/tesseract-ocr/5/tessdata
"$PY" sim/panel.py --warm-ocr "$TESS"
```

Choose a task. **Preview** grounds its first target and sends no input. **Run task** starts from a fresh desktop, performs the sequence and verifies the result. **Stop** or Escape while the panel is focused revokes the current run. The worker checks a one-way latch at the last host check before submitting each click, and between steps. A submitted click can still finish. The panel has no global input hooks. Its screen is a sequence of snapshots from an isolated browser, not a stream of the user's desktop. Closing the window stops the task and waits for cleanup.

| Task | Words supplied to Glide | Required outcome |
| --- | --- | --- |
| Archive Atlas | Files → Reports → Atlas → Archive | Only Atlas moves from Reports to Archive. |
| Pin Coral | Notes → Coral → Pin | Only Coral becomes pinned. |
| Save Lemon | Browser → Lemon → Save | After a loading delay, one real browser download named `lemon.txt` contains exactly `Lemon report` and a newline. |

The routes are scripted. For each step the Rust controller and warm Tesseract worker receive a word and 900 × 600 RGB frames. The model must find one exact word at confidence ≥85. The host sends coordinates only after a fresh pixel check. The simulator's state is read separately, before and after each trial, for scoring. A passing trial requires the expected click sequence and coordinates, file bytes, focus and all app state changes. The profile and downloads are discarded. The actor cannot select elements by DOM ID. This tests grounding and execution on controlled layouts. It does not measure open-ended planning, visual reasoning on arbitrary apps, physical takeover or performance relative to Skydive.

## Results

[Linux Chromium](../evidence/sim-linux.json) and [Windows Edge](../evidence/sim-windows.json) each passed 48/48 workflows with 160 delivered clicks and zero strays. On each host the initial capture path was calibrated against the optimized path for each trial. Initial RGB hashes matched across the four policies within each layout. The two systems use different browser and font environments. Four layouts × three tasks give only 12 observations per policy, so p95 here equals the slowest observed time.

| Capture and scheduling | Linux p50 / p95 | Windows p50 / p95 | Frames Linux / Windows |
| --- | ---: | ---: | ---: |
| Standard PNG, serial | 1,191 / 1,468 ms | 1,147 / 2,370 ms | 96 / 96 |
| Fast PNG, serial | 756 / 1,030 ms | 942 / 1,449 ms | 110 / 106 |
| Fast PNG, continuous | 846 / 1,109 ms | 1,117 / 1,938 ms | 229 / 239 |
| Fast PNG, paced | 782 / 1,126 ms | 970 / 1,630 ms | 118 / 125 |

The standard arm uses Playwright screenshots. The other three use Chromium's lossless PNG speed option. Fast serial beat standard serial in 12/12 matched tasks on each machine. All policies recheck before clicking. Continuous capture samples while OCR runs. Paced capture gives the inference worker up to 125 ms to answer before the next sample. It used about half the frames of continuous sampling and beat it on 11/12 Linux and 10/12 Windows pairs. Fast serial had the lowest median and tail on both hosts. The panel uses paced capture to keep sampling during long calls. Whether pacing misses short-lived changes needs separate measurement.

Timing covers first observation through state and file verification, excluding page startup, calibration, model startup and demo delays. Each step has a four-second budget. Unverified tasks score four seconds per planned step. The runner rotates policy order and retains errors. The [auditor](audit.py) checks complete successful experiments and recomputes summaries. [Negative controls](test_audit.py) alter individual receipts and timings to check rejection.

### Interruptions and control

The [Linux](../evidence/sim-interruptions.json) and [Windows](../evidence/sim-interruptions-windows.json) stress runs passed 30/30 trials each on a separate page, with zero unintended clicks. Five repeats covered a stable button, movement, a move back to identical pixels, occlusion, replacement during the final check, and Stop. The host denied all ten pending deliveries after Stop. Median time from disarming the host to its reply to the subsequent click request was 177 ms on Linux and 197 ms on Windows. That measures the arrival of a vetoed request, not physical emergency-stop latency. The stress run uses continuous sampling, independent of the panel's pacing.

The [Linux panel test](../evidence/sim-panel.json) exercised preview, Escape between steps and fresh runs. The headless worker checks on [Linux](../evidence/sim-panel-worker-linux.json) and [Windows](../evidence/sim-panel-worker-windows.json) show zero preview clicks and only the first accepted click when stopped after opening Files. A [delivery test](../browser/test_delivery.py) trips Stop during recapture. The [background experiment](../background/README.md) has a separate semantic interface and receives no credit in the pixel-only score.

## Reproduce

Use fresh output names. The benchmark defaults to preview and requires `--execute` to click. The dedicated stress and panel checks explicitly exercise execution inside their own fixtures. The panel check runs on a private virtual X11 server.

```sh
export OMP_THREAD_LIMIT=1
"$PY" -m unittest discover -s sim
"$PY" sim/trials.py --execute --warm-ocr "$TESS" --output desktop.json
python3 sim/audit.py desktop.json
"$PY" sim/interruptions.py --repeat 5 --warm-ocr "$TESS" --output interruptions.json
"$PY" sim/check_worker.py --warm-ocr "$TESS"
python3 browser/isolated.py "$PY" sim/check_panel.py --warm-ocr "$TESS"
"$PY" sim/record.py --warm-ocr "$TESS" --execute --output demo.webm
```
