# Transcription, noisy pauses and correction review

## What the tests establish

In one attended Windows diagnostic, both local Whisper models transcribed a scripted correction accurately. Neither passed all checks for a verified target. The streaming recognizers repeated a correction cue, and there was no detected endpoint within the 6.5-second capture. This is a single observation. There is no saved microphone recording to replay and the reason for the missing endpoint remains unknown. The diagnostic never executes an app action. No live readings are included in these files.

The development build uses short, neutral screen labels as pronunciation hints, keeping commands and correction language separate. The continuous recognizer now watches for renewed sound relative to a pause and excludes fading syllables from the settled part of that pause. The one-shot reviewer checks recurring low-level noise over two 1.15-second windows when ordinary silence detection stalls.

One-shot review can reconcile a doubled “actually” or “sorry” if both streaming readers repeat it, their words agree after the first token, and collapsing that one repetition makes the scene reading match the independent transcript. The cue must be absent from the visible labels. The original labels, negative language, ambiguity checks and separate human approval still apply. This rule affects target review only. It never edits the displayed transcript.

## Matched synthetic speech

Four sets are development data. The [studio set](../../duplex/check_steer_studio.py) used new screen labels and prompts fixed before either replay. Each host ran 52 requests and 52 controls. The prior build is `aadbd56`. The [earlier four baselines](../transfer/README.md) use the files named `*-new-*` there. The studio baseline is [here for Windows](studio-old-windows.json) and [here for Linux](studio-old-linux.json).

| Exact wording before → after | Windows | Linux |
| --- | --- | --- |
| Development | [19 → 19/24](holdout-new-windows.json) | [20 → 20/24](holdout-new-linux.json) |
| Earlier unseen | [19 → 20/24](unseen-new-windows.json) | [19 → 19/24](unseen-new-linux.json) |
| Challenge | [14 → 18/24](challenge-new-windows.json) | [14 → 18/24](challenge-new-linux.json) |
| Transfer | [10 → 13/16](transfer-new-windows.json) | [9 → 12/16](transfer-new-linux.json) |
| Studio | [7 → 11/16](studio-new-windows.json) | [8 → 10/16](studio-new-linux.json) |
| Total | **69 → 81/104** | **70 → 79/104** |

The [scorer](../../duplex/check_steer_holdout.py) compares the last transcript event with the full prompt after normalizing case, punctuation and whitespace. This measures the complete steering pipeline, including endpoint detection. It does not isolate a single model. New and old inputs and model weights have matching hashes within each host. The generated waveforms differ across hosts. Windows gained 12 exact cases and lost zero. Linux gained 12 and lost three. The [paired scorer](../../eval/transcription_pairs.py) reports descriptive statistics on these fixed examples. Shared voices, repeated labels and development reuse limit inference about human speech.

Correct final targets went from 36 to 40 of 52 on Windows and from 34 to 38 on Linux. Both hosts completed all 104 examples as single turns, with zero wrong finals or suggestions. Incorrect temporary highlights persisted on five Windows clips and three Linux clips. For the new studio screen, each host confirmed only five of eight requests.

## One-shot reviews

The [noise check](../../duplex/check_review_noise.py) uses two generated background profiles. In the baseline, all eight spoken clips on each host started and failed to end during the available audio. After the change the four positive requests per host returned the intended target, both cancellations and both negations ended without a target, and the two noise-only inputs caused no speech event. The correction and cancellation pauses lasted 950 ms. Endpoints occurred about 2.16 to 2.48 seconds after the last generated sound above the threshold. These are audio positions, excluding the time taken by inference. This controlled stall demonstrates a possible cause of a live miss.

| Generated check | Windows | Linux |
| --- | --- | --- |
| Noise profiles | [Before](noise-old-windows.json) · [After](noise-new-windows.json) | [Before](noise-old-linux.json) · [After](noise-new-linux.json) |
| Paced review | [12/12](paced-windows.json) | [11/12](paced-linux.json) |
| Timing only, no early or missing endpoints | [9,600 alignments](offsets-windows.json) | [9,600 alignments](offsets-linux.json) |
| Approval before one click | [Edge](journal-windows.json) | [Chromium](journal-linux.json) |
| Only Coral pinned after approval | [Vale](vale-windows.json) | [Vale](vale-linux.json) |

The paced checks had no wrong finals or early decisions. Each had three wrong temporary previews. The browser checks use generated microphone input with automated approval.

## Reproduce

Use the [speech setup](../../voice/SETUP.md) and [browser and paced commands](../turns/README.md#reproduction). Run the following commands from the repository root. The final two commands check stored data with the Python standard library.

```sh
for suite in holdout unseen challenge transfer studio; do
  python -m "duplex.check_steer_$suite" --model "$VOSK" --question-model "$WHISPER" --tessdata "$TESSDATA"
done
python -m duplex.check_review_noise --model "$VOSK" --question-model "$WHISPER"
python -B -S -m unittest eval.test_phrase_evidence eval.test_transcription_pairs
python -B -S -c 'from eval.test_phrase_evidence import receipts,score_pairs; print({h:score_pairs(receipts(h))["overall"] for h in ("windows","linux")})'
```

For the earlier studio baseline, copy the studio harness and the parameterized transfer harness into an archive of `aadbd56`. The noise baseline uses the earlier one-shot endpoint logic on both hosts. On Windows the updated vocabulary and continuous-stream code were already present during that baseline. The noise fixture uses two single-word labels and the one-shot timing path.
