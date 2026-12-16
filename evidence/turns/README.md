# Corrections after a pause

This development build was compared with `915b6d1` on a Windows laptop and on Linux. The two tests measure different parts of Glide. The paced test uses the one-shot voice review provider. The three vocabulary tests exercise the underlying checked steering provider without real-time pauses between packets.

## What changed

The [review provider](../../duplex/review_stream.py) keeps the two Vosk readers running across pauses. During near silence it starts a disposable local Whisper pass after six 50 ms frames when it has a partial reading. It discards that work if sound resumes. Long runs of digital zero inside a request are shortened for this pass. Speech samples are preserved. A rise above the local pause level restarts the wait. The provider requires 23 quiet frames and the normal endpoint checks before releasing a result. During near silence, at least 21 consecutive frames must also satisfy that stricter threshold. Sustained background noise can require a full decode afterward. This does not guarantee that every correction arrives before the endpoint. A button proposal still needs explicit approval.

The [checked recognizer](../../duplex/checked_stream.py) now shows a tentative target only after live agreement between the scene-constrained and unrestricted Vosk readings. These use the same acoustic model. The final [agreement check](../../duplex/steer_consensus.py) also considers Whisper. It recognizes more ways of asking for a location or revising a request and rejects conflicting labels. The simple Vosk-only panel retains its earlier preview behavior.

## Paced requests

The same three direct requests, five corrections and four controls were delivered every 50 ms on each host. Corrections and several controls include pauses from 250 to 950 ms. An early final can be wrong even though the request at the start of the clip was clear. No click was possible in this benchmark.

| Host | Direct before → after | Corrections before → after | Controls correctly withheld before → after | Premature finals before → after | Median direct delay before → after |
| --- | --- | --- | --- | --- | --- |
| [Windows](paced-new-windows.json) · [baseline](paced-old-windows.json) | 3/3 → 3/3 | 1/5 → 5/5 | 3/4 → 4/4 | 3 → 0 | 1,187 → 1,154 ms |
| [Linux](paced-new-linux.json) · [baseline](paced-old-linux.json) | 3/3 → 3/3 | 1/5 → 4/5 | 4/4 → 4/4 | 0 → 0 | 1,804 → 1,525 ms |

On Windows, the earlier build committed to the initial label before two corrections and a cancellation. The new provider made zero wrong final selections in this small test. Linux declined the seventh clip when the independent reading disagreed. The synthetic samples informed development. Delay is measured from the last sample above the fixed level threshold to the first observed end of turn. It excludes human response, browser startup and approval. The three-item medians are descriptive. Other work on each machine and changes in CPU scheduling can affect them.

The first launcher rerun exposed a cancellation failure despite the paced tests passing. In a narrower timing test, the fading first word counted as part of the pause and 9 of 50 millisecond offsets finished early. After the timing fix we swept all 1,200 possible sample offsets at 24 kHz for each of the eight clips with pauses. The [endpoint test](../../duplex/check_pause_offsets.py) assumes a stable transcript and tests the timing rule alone. It does not run inference. [Windows](offsets-windows.json) and [Linux](offsets-linux.json) each ended all 9,600 trials with no early decisions.

## Checked steering on 72 generated clips per host

Each row includes 12 requests and 12 controls. The first two sets are development data, including the set named `unseen` from the [previous evaluation](../voice-action/README.md). A separate author froze the challenge with new labels and instructions before the baseline run. The recognizer developers did not use the challenge to tune this build.

| Corpus | Correct Windows targets before → after | Correct Linux targets before → after | Controls that showed a wrong preview on each host before → after |
| --- | --- | --- | --- |
| [Development](holdout-new-windows.json) | 10 → 10 | 10 → 10 | 6 → 1 |
| [Earlier unseen](unseen-new-windows.json) | 7 → 11 | 7 → 9 | 7 → 0 |
| [New challenge](challenge-new-windows.json) | 3 → 4 | 3 → 4 | 3 → 0 |

All 36 controls on each host ended without a selection or suggestion. Wrong control previews fell from 16 to 1, with a cost. Requests with any preview fell from 32 to 22 on Windows and 31 to 24 on Linux. The new build showed no incorrect preview on positive cases. Only four of twelve unfamiliar requests were confirmed on each host. The remaining eight were declined. Exact wording totals were unchanged at 52/72 on Windows and 53/72 on Linux. Selecting targets more reliably does not establish improved transcription.

Every old/new pair has matching inputs, models and fixture images within its host. The generated waveforms differ across hosts. Each set uses three synthesized speakers. The replays cannot estimate performance with a new human speaker.

## Browser integration

[Windows Edge](journal-windows.json) and [Linux Chromium](journal-linux.json) each handled a 950 ms pause before a correction to Toolbar. They also withheld approval after a 950 ms pause before “actually never mind”. The test uses Web Audio, the real worklet and local models. Playwright supplies generated audio and separate approval. The final journal action ran exactly once. In the Vale desktop simulator, [Windows](vale-windows.json) and [Linux](vale-linux.json) both pinned only Coral after approval, with unchanged files and no downloads.

## Live speech

The [physical Windows correction](attended-repair-windows.json) reached the microphone, speech detector and end of turn. There was no capture gap, stream error, proposal or click. The outcome is a miss. The separate [earlier direct request](../voice-action/attended-direct-windows.json) succeeded on the previous version. These tests do not establish that spontaneous speech works reliably.

## Local diagnostic

The [comparison tool](../../native/web_control/README.md#compare-local-decoders) replays the same input with the journal's two initial button names. It compares the two streaming readings at the first detected endpoint with two full-length Vosk readings and two full-length Whisper readings. The live journal can verify a shorter span of audio. A full-length match therefore cannot prove that the journal accepted a correction. This diagnostic has no approval or execution step.

In Windows Edge and Linux Chromium, all six readings of one generated correction included the intended final button. Both full-clip Whisper models matched. Separate runs with private mode and with Discard returned only the synthetic-input and sharing flags on both hosts. The attended Windows comparison returned no readings. That result cannot distinguish timing, microphone quality or a decoder mismatch.

## Reproduction

Use the [local voice environment](../../voice/SETUP.md) with the English Vosk small model, pinned Whisper base.en Q5_1, FFmpeg with Flite, Playwright, and local OCR dependencies. From the runtime directory run the following. Add `--edge` to browser checks on Windows.

```sh
python -m duplex.check_pause_offsets
python -m duplex.check_turns --model "$VOSK" --question-model "$WHISPER"
for suite in holdout unseen challenge; do
  python -m "duplex.check_steer_$suite" --model "$VOSK" --question-model "$WHISPER" --tessdata "$TESSDATA"
done
python -m native.web_control.driver --headless --verify-voice --speech-model "$VOSK" --question-model "$WHISPER"
python -m sim.check_voice_review --speech-model "$VOSK" --question-model "$WHISPER"
python -B -S eval/audit_turns.py
```

For the baseline use a separate archive of `915b6d1` with only the two new harnesses copied into duplex. Pass `--prior` to the paced harness to select that archive's CheckedStream. The earlier two sets reuse the archived measurements. Running `--prior` in the current checkout still uses the current grammar, so it cannot reproduce the old parser. The standard-library audit checks saved report consistency, input matches and outcomes. It does not rerun the models.
