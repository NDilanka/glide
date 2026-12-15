# Pixel tracking in a moving browser fixture

Glide receives a screenshot of a local canvas, locates a requested colored marker and clicks within the field. Other colors move as decoys. The tracker does not read the target coordinates, DOM hitboxes or JavaScript state while deciding. Afterward, the fixture reports the last rendered target position and any trusted pointer event. The harness independently recomputes whether the pointer reached the marker and checks that no input arrived in cancellation or disappearance trials.

## Run

Use the installed Glide panel environment. On Linux, use the Chromium cache printed by `language/setup.sh`.

```sh
cache="${GLIDE_LANGUAGE_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/glide-language}"
PLAYWRIGHT_BROWSERS_PATH="$cache/chromium" "$cache/panel-env/bin/python" -B \
  -m sim.motion.harness --execute --output motion-linux.json
```

On Windows, use the panel interpreter after `windows\Setup-Language.cmd`.

```powershell
.\.glide-venv\Scripts\python.exe -B -m sim.motion.harness --edge --execute --output motion-windows.json
```

`--speeds 90 240 420` sets target speeds in CSS pixels per second. Use `--targets coral mint amber` to select colors and `--repeats` to choose the number of paired trials per speed and color. Use a new filename for each report. The harness opens a fresh offline browser context for every trial, blocks network requests, and sends clicks only to the fixture page.

## Read the report

Both strategies use the same detector and default 120 ms decision delay. Serial takes an initial observation, waits, and aims at that first position. Paced samples during the delay and aims at the latest confirmed position. Both take a fresh screenshot immediately before delivery and withhold input if it lacks the target. The fixed wait simulates decision work. The report compares this open-loop baseline with updating an observation during the wait on a synthetic moving task.

Hit latency measures time from fixture start to the trusted pointer event on successful trials. Aim age measures the interval between the screenshot estimate and dispatch. The report includes counts, median and nearest-rank 95th percentile alongside the raw trial records. Timing depends on the host and browser. Disappearance and cancellation use separate trials and any delivered input in those trials fails the run.

In the recorded Linux Chromium run, paced tracking hit 27 of 27 moving targets and serial aiming hit 7 of 27. The median aim age was 20 ms for paced tracking and 176 ms for serial aiming. Both modes withheld clicks in the cancellation and disappearance cases. [Linux trial records](evidence-linux.json)

## Bounded predictive comparison

The original Edge receipt has one paced miss: amber, 420 px/s, seed 3. The trusted event at (493, 160) was 17.96 px from the rendered center (509.59, 166.87), outside its 16 px radius. The estimated aim age was 31.02 ms and the fixture-start-to-event interval was 215.2 ms. The exact screenshot presentation time is unknown. [Original Edge evidence](../../evidence/alpha3/motion-windows.json)

Run the three modes on fresh, offline fixture pages. The serial and paced controllers come directly from the original harness. The predictive controller uses the last three pixel observations, estimates velocity from their screenshot midpoints, and checks the middle sample for a change in direction. It extrapolates by at most 25 ms and 6 nominal pixels (at most 6.5 after rounding), requiring the candidate to remain a confirmed target-colored pixel. Nearby decoy pixels, an ambiguous marker, a stale capture or a discontinuous jump withhold input. An unstable direction falls back to the fresh center. A target can still change between the last screenshot and Playwright submission.

```powershell
.\.glide-venv\Scripts\python.exe -B -m sim.motion.predictive --edge --execute --user-pace-ms 120 --output motion-predictive-windows.json
py -3 -m sim.motion.analyze motion-predictive-windows.json
```

On Linux, run the same module with the panel Python and Chromium cache shown above, omitting `--edge`. `--user-pace-ms` sets the minimum observation time after the first predictive screenshot, subject to the decision delay. Every trial measures wall time including browser-context setup, scoring and teardown. Every trusted event supplies its actual elapsed time from fixture start; the predictive rows also measure final capture start through click acknowledgement. Paired mode order rotates by seed. Each negative trial checks the independent fixture event list; cancellation checkpoints cover initial capture, pacing, final confirmation and pre-dispatch. The window-scoped event can already have taken effect once submitted.

| Linux Chromium, 27 moving trials per mode | Hits | Median center error | Median start to pointer event |
| --- | ---: | ---: | ---: |
| Serial | 6 | 40.64 px | 202.5 ms |
| Paced | 27 | 4.39 px | 211.9 ms |
| Predictive | 27 | 1.31 px | 218.7 ms |

The 92-trial comparison withheld all inputs on disappearance, ambiguity/crossing and cancellation trials. At 420 px/s, median center error fell from 7.31 px (paced) to 1.58 px (predictive). [Raw 92-trial receipt](evidence-predictive-linux.json)

With the predictor fixed, an additional run at 160/360/600 px/s yielded 9/9 hits for both fresh modes. Paced had lower median center error there (0.87 vs 2.94 px), while predictive had lower maximum error (5.78 vs 10.60 px). A separate 300 ms dwell run hit 3/3 amber trials at 420 px/s, with a median start-to-event interval of 430.5 ms. These small, host-sensitive samples show no universal accuracy or latency advantage. [Additional speeds](evidence-extra-speeds-linux.json) · [300 ms dwell](evidence-pace300-linux.json)
