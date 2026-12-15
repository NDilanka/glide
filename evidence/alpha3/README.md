# Development evidence · December 15, 2026

**Launch on hold.** These are local development results. The [capability matrix](../../PARITY.md) describes what is still missing. There was no matched test against Skydive.

## Independent requests and corrections

A separate prompt author received the supported operation descriptions and data schema without seeing source, tests or examples. The [16 requests](../../eval/desk.json) were frozen before evaluation. They contain 11 supported requests and five requests that should be declined. The benchmark only executes an exact match and uses temporary test data.

| Stage | Windows | Linux | Verified operations per host |
| --- | ---: | ---: | ---: |
| First, blind | [7/16](desk-before-windows.json) | [7/16](desk-before-linux.json) | 2/15 |
| After parser changes, known requests | [16/16](desk-after-windows.json) | [16/16](desk-after-linux.json) | 15/15 |

Both hosts initially declined all five unsupported requests correctly. The nine misses included multi-sentence Word instructions, chart data expressed as “has”, “at” or parenthesized counts, and combinations with simulator tasks. The revised parser preserves quoted title and body text, validates chart row counts and order, and requires a full match before accepting either form. It still has a bounded vocabulary. Results on the second pass cannot predict success on new wording.

The original [Windows](qualification-windows.json) and [Linux](qualification-linux.json) development qualification runs matched 96/96 known plans, including 33 refusals, with 73 verified actions each. The first 80 are the regression set. Windows combined an 80-case batch and 16 additional cases. Linux replanned all 96 and reused receipts from 61 identical workflows, executing the two additional workflows separately. The [Windows](preview-windows.json) and [Linux](preview-linux.json) preview set matched 18/18 with 17 verified actions each. These totals overlap earlier testing.

After revising the parser, all 96 qualification plans matched on [Windows](replan-qualification-windows.json) and [Linux](replan-qualification-linux.json). All 18 preview plans matched on [Windows](replan-preview_requests-windows.json) and [Linux](replan-preview_requests-linux.json). These checks were planning-only. The earlier effect reports remain separate.

## What ran on each host

| Check | Windows laptop | Linux development box |
| --- | --- | --- |
| Four-step approved workflow | [Edge simulator, Word, WSL Calc and PDF](project-windows.json) | [Chromium simulator, Writer, Calc and PDF](project-linux.json) |
| Six paired planner requests, median of pairs 2–6 | [8,298 ms cold, 1,043 ms reused](warm-windows.json) | [6,467 ms cold, 618 ms reused](warm-linux.json) |
| Four launcher choices and workbench | [Edge, headless](launcher-windows.json) | [Chromium, headless](launcher-linux.json) and [headed on Xvfb](workbench-headed-linux.json) |
| Local text answer isolated from Run | [5 visible updates](answer-windows.json) | [5 visible updates](answer-linux.json) |
| Input cancellation | [Shortcut message](stop-key-windows.json) and [review panel](controls-windows.json) | [Floating Stop and revision](controls-linux.json) |
| Simulated microphone in Live lab | [Preview and replay cancelled](stop-live-windows.txt) | [Preview and replay cancelled](stop-live-linux.txt) |
| Motion, 27 targets per strategy | [Paced 27, predictive 27](motion-predictive-windows.json) | [Paced 27, predictive 27](../../sim/motion/evidence-predictive-linux.json) |

The Windows model's first reused-session request took 11,595 ms compared with 7,977 ms for the cold control. Reuse helps subsequent requests. The test also checks worker retirement after Stop, restart and idle timeout. No general first-response speedup follows from this sample.

The [motion experiment](../../sim/motion/README.md) uses a synthetic decision delay. Median center error decreased from 6.30 to 2.29 pixels on Windows and from 4.39 to 1.31 pixels on Linux. Median time to pointer input increased from 218.3 to 222.9 ms and from 211.9 to 218.7 ms respectively. The [first Windows paced run](motion-windows.json) missed one target. All cancellation and ambiguity checks in the predictive comparison withheld input.

The [Windows Word tests](heading-windows.json) verified one heading change and zero changes after revocation or document replacement. An earlier Save As approach stalled on a read-only document. [WordOpenXML export](../../native/WORD_HEADING.md) avoids that dialog. [Writer on private X11](../../native/writer_x11/evidence-linux.json) saved the expected ODT after 16 chords. A separate interrupted run retained only “Par” after explicit approval to save that partial state. Ordinary physical Linux desktops remain untested.

## Attended window capture

In the [first test](attended-windows.json), the query was visible in the reader. That left a possible self-match. The [stricter Edge test](attended-strict-windows.json) hid the query and used a separately selected test window. Glide refused an absent phrase, localized all three labels near the expected center and stopped sharing. The three waits were 315, 863 and 352 ms. The median of 352 ms includes display changes, capture and any repeat OCR. This small test does not measure general desktop reaction time. No image or audio is stored here.

On six generated scenes, production RGB OCR agreed with baseline boxes on [Windows](ocr-windows.json) and [Linux](ocr-linux.json). Grayscale missed a duplicate colored label on both hosts. That optimization was rejected. Selected-crop worker medians were 12.76 and 8.24 ms respectively. Whole-window work costs more.

## Voice remains experimental

The latest [attended Cancel check](../next/README.md) missed three of three attempts. Synthetic Stop tests cannot supersede that result. The Windows shortcut test uses an own-queue notification, with no physical keystroke. Keep manual Stop available.

[Linux hands-free](agreement-linux.jsonl) matched 10/32 original and 6/9 additional synthetic commands, with no activations on 70 negative clips. [Windows SAPI](agreement-windows.jsonl) matched 3/8 and 1/3, with no activations on 22 negative clips. These surveys use different voices. [Whisper trials](../../voice/experiments/README.md) did not justify changing the production recognizer. Two-clap Stop detected 9/9 standard synthetic pairs per rate. It missed harder pairs and fired on a separate pair of similar impacts on [both](audio-windows.jsonl) [hosts](audio-linux.jsonl).

## Reproduce

Run `python3 eval/audit_development.py` from the repository root for consistency checks and per-report hashes. Run `python3 -m unittest discover -s eval` for checks that deliberately alter copies of the reports. Reports are unsigned. The audit cannot establish who performed a physical action.

For an end-to-end rerun, follow the [language evaluation instructions](../../eval/README.md) with `eval/desk.json` as both input and held-out file. The first-pass implementation is at Git commit `4a711d2`. Use fresh report destinations. Run [launcher checks](../../LAUNCHER.md), [window checks](../../observer/README.md), [markup checks](../../live/ANNOTATIONS.md) and [workbench checks](../../native/workbench/README.md) separately. Use disposable inputs and close Word before running Windows document tests.
