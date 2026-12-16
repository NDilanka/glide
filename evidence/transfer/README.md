# Voice corrections under load and on unfamiliar screens

These are generated-audio tests of a development build against `45dd782`. The latest live Windows comparison returned no recognized words. There is no evidence here that the scheduling bug explains the [earlier physical miss](../turns/attended-repair-windows.json). The live correction remains unverified.

## A correction while the first decode is busy

A one-shot button request may start a local verification while the user pauses. If that job still owned the model when the user finished a correction, Glide could end the turn without checking the full request. [ReviewStream](../../duplex/review_stream.py) now retains one complete candidate until the model is free. A simple grounded label or agreement between the streaming readers can justify waiting. Only the normal final agreement check can release a target for review. New speech, a view change or Stop discards the pending candidate. No correction can click a button without separate approval.

The [controlled replay](../../duplex/check_slow_review.py) holds the first verification until all generated packets arrive. On each host, both builds received identical input with a 650 ms pause. The original build emitted an end event without the corrected target. The new one verified the complete turn and produced Toolbar once. Both builds withheld proposals on “actually never mind” and Stop. Stop also prevented a second decode. The lengths in the reports describe the audio submitted to each decoder, not elapsed time. This forced event ordering cannot estimate how often the race occurs.

- Windows [before](slow-old-windows.json) and [after](slow-new-windows.json)
- Linux [before](slow-old-linux.json) and [after](slow-new-linux.json)

## Checked steering

The parser now handles more ways of asking where something appears, including embedded questions, references to the current window and explicit corrections. The first three sets are development data. A separate author froze [16 transfer cases](../../duplex/check_steer_transfer.py) before either replay. Their labels and utterances differ from the earlier sets. Each host has matching audio, screen and model hashes for each pair. Generated audio differs between hosts.

| Correct final targets | Windows before → after | Linux before → after |
| --- | --- | --- |
| Development | [10](../turns/holdout-new-windows.json) → [10/12](holdout-new-windows.json) | [10](../turns/holdout-new-linux.json) → [10/12](holdout-new-linux.json) |
| Earlier unseen | [11](../turns/unseen-new-windows.json) → [11/12](unseen-new-windows.json) | [9](../turns/unseen-new-linux.json) → [9/12](unseen-new-linux.json) |
| Earlier challenge | [4](../turns/challenge-new-windows.json) → [7/12](challenge-new-windows.json) | [4](../turns/challenge-new-linux.json) → [7/12](challenge-new-linux.json) |
| New transfer | [3](transfer-old-windows.json) → [4/8](transfer-new-windows.json) | [3](transfer-old-linux.json) → [4/8](transfer-new-linux.json) |
| Total | 28 → 32/44 | 26 → 30/44 |

No wrong final targets or suggestions appeared in the 88 clips per host. Three controls per host showed a wrong temporary preview, including two in the new set. The continuous recognizer split two transfer cases into multiple turns, including a cancellation. These are unresolved failures. Exact wording stayed at 62/88 on each host. The improvement was in interpreting the recognized words. This test uses the checked continuous recognizer with unpaced packets, separate from one-shot review.

## Application checks

- The paced review test passed [12/12 on Windows](paced-windows.json) and [11/12 on Linux](paced-linux.json). Linux missed correction 7. Neither host had early decisions, wrong final targets or packet gaps. Each showed three incorrect previews. Median delay from the last generated sound to a decision on three direct requests was 1,154 ms on Windows and 1,447 ms on Linux.
- The journal in [Edge](journal-windows.json) and [Chromium](journal-linux.json) respected a correction and a veto after 950 ms pauses. Each ran zero clicks before approval and one afterward. Approval was automated in this check.
- Vale on [Windows](vale-windows.json) and [Linux](vale-linux.json) pinned only the intended item, with files unchanged and no downloads.

## Reproduction

Use the [local voice setup](../../voice/SETUP.md) and [paced and browser commands](../turns/README.md#reproduction). Include `transfer` in the loop over steering suites. Run the following from the project root.

```sh
python -m duplex.check_slow_review --model "$VOSK" --question-model "$WHISPER"
python -B -S eval/audit_transfer.py
```

For the old build use a separate copy of `45dd782` with the transfer and slow replay harnesses copied in. The old slow replay is expected to exit with status 1 after printing its failed repair case. The standard-library audit checks the stored results without rerunning inference.
