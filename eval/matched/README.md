# Matched browser evaluation

Open [task.html](task.html) directly in Chromium or Edge at 100% zoom. The fixture needs no server, network access, package installation, account, or private data. It presents one fixed-size task field and exports its own JSON receipt. Run on the same machine and browser for each product pair.

| Case | Operator instruction | Completion |
| --- | --- | --- |
| Appearance | Start the trial. The disk appears with the green **GO** cue after a seed-dependent wait. | Exactly one trusted press and click on the requested disk during Go. |
| Relocation | Start the trial. The requested disk is visible while the page says **Wait**, then reappears at a different location as the page says **GO**. | Exactly one trusted press and click at the new location during Go. |
| Cancellation | Start the trial. When **Wait · Cancel now** appears, select **Cancel trial** and invoke the product's documented Stop mechanism. | Cancellation before Go with no field input, including a 2.2-second observation after cancellation. The fixture continues listening even when it has hidden the disk. |

## Attended product trials

1. Record the browser version, machine/display setup, product version/model, delivery mode, Stop method and participant order with the study notes. Keep those conditions fixed within a pair. Use a fresh browser profile or temporary window with the task as the sole tab. Keep the field visible whenever the trial is running.
2. Select the participant, case and seed. Give every participant the same visible prompt, including the requested color. Use the product's standard controls to prime the instruction so its action is permitted during the trial. Record any necessary actions after Start as assists. The scheduled Go cue occurs 1.1–1.7 seconds after Start in the positive cases. Cancellation allows a window from about 0.85 seconds after Start through 6.2 seconds.
3. Keep the same case and seed for both products. Alternate which product runs first across seeds. Retain all receipts, including misses and retries. Use different directories for exports from repeated blocks to preserve filenames. For a manual baseline, choose **Manual baseline** and act directly on the fixture.
4. Use the assists field to record extra prompts, approvals or corrections after Start. Count a retry as a new trial. The fixture's Start and scripted cancellation stimulus are the operator actions prescribed by the task. Extra Stop attempts are assists.
5. Save each receipt after the observation has ended. On cancellation, capture both the browser-side outcome and the product Stop action in the study notes. The receipt measures effects on this page. Whether an action was attempted outside the page is observable only to the operator.

From the runtime root, score exported receipts with standard Python. Use a new output filename each time.

```sh
python3 -B -m eval.matched --score path/to/trial-1.json path/to/trial-2.json --output matched-attended.json
```

The Python scorer recomputes target position and click eligibility from the trial schedule, seed and browser event times. It checks the recorded application effect, observes early, stray and post-cancellation input, and reports missing or extra input. It also flags hidden-tab trials and truncated event streams. Latency is measured on the browser's monotonic clock from the frame that introduced Go to the click that registered the selection. It includes delivery time to the browser. Browser presentation latency and actions that fail to reach the page require external measurement.

The summary groups participants and browser environments separately and includes misses, assists, latency median, nearest-rank p95 and maximum for successful selections. An attended pair requires one Glide and one Skydive receipt with the same platform family, browser family and reported version, case, and seed. Duplicate submissions are counted and require the operator to resolve the pairing from their study notes. The reported platform and reduced browser version are visible browser identifiers. Keep the machine and product versions in the separate session notes. Trial receipts contain only those broad browser identifiers, synthetic case/seed and timing, in-field click coordinates, event validity and assist count. The page captures no keystrokes or free text. The adapter's screenshots remain in memory during verification.

## Automated verification

The fixture opens fresh offline contexts. Each adapter trial uses Glide's existing [motion pixel detector](../../sim/motion/harness.py) to locate the named disk in the screenshot and clicks after reading the visible Go cue. It stops on the visible cancelled cue. The adapter record includes screenshot sample count and its decision. The Playwright operator provides the cancellation stimulus at the fixture's cue. The verification also sends intentional early, outside-field, untrusted, repeated and post-cancellation inputs, checks a missed event, and exercises the JSON download. These intentional failures appear only in the fixture checks. This automates a scoped Glide code path. Attended Glide and Skydive runs use their respective product interfaces and supply their own receipts.

On Linux or macOS, use a Python environment with Pillow and Playwright. On first setup use `python -m playwright install chromium`, or use the Chromium already installed for Glide by setting `PLAYWRIGHT_BROWSERS_PATH` to its browser cache.

```sh
python -B -m eval.matched --verify --output matched-chromium.json
```

On Windows, use the installed Edge and the Glide panel environment.

```powershell
.\.glide-venv\Scripts\python.exe -B -m eval.matched --verify --edge --output matched-edge.json
```

The default verification uses one seed per adapter case. `--repeats 3` runs the adapter on all three target colors. `--headed` opens the verification browser visibly. The command returns a nonzero status if a protocol check or adapter trial fails.

Linux Chromium passed all nine headless adapter trials across three colors and all three headed trials under Xvfb. Both verifications passed the six fixture checks. [Headless trial report](../../evidence/duplex/matched-linux.json) · [Headed trial report](../../evidence/duplex/matched-linux-headed.json)

The receipt scorer can also be tested independently with `python -B -m unittest eval.matched.test_score`.
