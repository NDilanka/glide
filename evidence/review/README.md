# Spoken corrections, review and moving downloads

## Live microphone on Windows

In [one attended journal trial](attended-repair-windows.json), the user enabled the microphone and spoke a correction from Menu to Toolbar. Glide offered Toolbar, received a separate approval and verified the expected application change. There were no audio gaps or intermediate highlights. The 7,428 ms interval starts when the page began listening and includes the user's response and speech. No words or audio are in the receipt.

This trial used commit `70ed618` before the new manual finish control. One success cannot establish a success rate. The [earlier missed attempts](../phrases/README.md) still matter. The subsequent automated tests below used generated input.

## Voice targets on the same audio

Each host processed 60 requests and 60 controls on six generated screens. The [paired audit](../../eval/audit_review.py) checks matching input and model hashes for each before/after pair. The baseline uses the [five previous boards](../phrases/README.md) plus the new recipe organizer on the same starting code. The audio generated on Windows differs from Linux.

| Result across six boards | Windows before | Windows after | Linux before | Linux after |
| --- | ---: | ---: | ---: | ---: |
| Correct final target out of 60 | 41 | 44 | 39 | 43 |
| Wrong final target on any clip | 0 | 0 | 0 | 0 |
| Exact transcript out of 120 | 91 | 91 | 90 | 91 |
| Controls with an incorrect temporary highlight | 6 | 4 | 4 | 2 |
| Controls completed without a final or suggestion | 59 | 59 | 59 | 59 |

No previously correct final was lost. The increase in confirmed targets came primarily from interpreting more requests with the same words. Exact text uses normalized full-utterance equality and is sensitive to endpoint detection. These results do not establish better human transcription accuracy.

| Requests answered correctly | Windows | Linux |
| --- | ---: | ---: |
| [First development board](../../duplex/check_steer_holdout.py) | [10/12](holdout-new-windows.json) | [10/12](holdout-new-linux.json) |
| [Earlier unseen board](../../duplex/check_steer_unseen.py) | [11/12](unseen-new-windows.json) | [10/12](unseen-new-linux.json) |
| [Challenge](../../duplex/check_steer_challenge.py) | [9/12](challenge-new-windows.json) | [9/12](challenge-new-linux.json) |
| [Transfer](../../duplex/check_steer_transfer.py) | [5/8](transfer-new-windows.json) | [5/8](transfer-new-linux.json) |
| [Studio](../../duplex/check_steer_studio.py) | [5/8](studio-new-windows.json) | [5/8](studio-new-linux.json) |
| [Recipe organizer](../../duplex/check_steer_fresh.py) | [4/8](fresh-new-windows.json) | [4/8](fresh-new-linux.json) |

Recipe cases 8 and 11 produced multiple turns on each host. The scorer counts neither as a successful single-turn decision. Both [Windows](fresh-old-windows.json) and [Linux](fresh-old-linux.json) began at one correct request in eight on this screen. All six sets are development evidence. Repeated voices, reused prompts and tuning on failures limit generalization.

## Understanding the request when words are supplied

The [resident portal](../../duplex/check_locator_language.py) and [leisure center](../../duplex/check_locator_unseen.py) checks each contain 24 positive requests and 24 controls. Each is scored once as typed text and once with identical simulated transcripts passed to the speech decision logic. No acoustic model runs. The initial measurements on newly written prompts are distinct from reruns after development.

| Input | Baseline typed / transcripts | First run on new prompts | After development |
| --- | ---: | ---: | ---: |
| Resident portal | [6 / 13](locator-baseline.json) | [14 / 14](locator-initial.json) | [24 / 24](locator-final.json) |
| Leisure center | [4 / 6](locator-unseen-baseline.json) | [7 / 7](locator-unseen-initial.json) | [21 / 21](locator-unseen-final.json) |

Both final paths withheld all 48 controls. Keep the three missed leisure center requests in the test set.

## Review behavior

- In the [Windows journal](manual-windows.json) and [Linux journal](manual-linux.json), the microphone closed at **Done speaking**. A correction after 2.5 seconds of silence reached review. The page received zero clicks before approval and one afterward. Both runs also checked silence, late cancellation, Stop during verification, a full queue and a keyboard finish.
- The [Windows](manual-vale-windows.json) and [Linux](manual-vale-linux.json) Vale runs pinned only Coral. They changed no files. The measured time from Done to the outline was 2,107 ms on Windows and 2,484 ms on Linux. These are single runs, not percentiles.
- An [alternating Linux comparison](manual-refusal-linux.json) measured the same generated veto three times per condition. Skipping a redundant full decode when both completed readings already exclude approval reduced median Done-to-refusal time from 1,166 ms to 115 ms. All six attempts declined the request. Positive decisions still require independent verification.
- [Automatic Linux timing](paced-linux.json) gave 11/12 correct decisions, one incorrect temporary highlight and zero wrong finals. The [journal](journal-linux.json) and [Vale](vale-linux.json) checks passed. [Choosing from the visible list](choices-linux.json) recovered from a scripted miss without opening the microphone. Replaced and held controls could not authorize a new action.
- In an earlier automatic Edge run an assertion requiring both temporary highlights failed before a final could be scored. [Shifting the start of a clip](../../duplex/check_preview_offsets.py) probes sensitivity to packet alignment. [Linux](preview-linux.json) previewed the final label 40/40 times and both labels in order on 20/20 corrections. The probe drives the recognizer without wall-clock pacing, Whisper, rendering or clicks. A temporary highlight can be too brief to notice.

The [typing recovery check](typed-repair-linux.json) starts typing while speech is in progress. The microphone closed, an obsolete reading was discarded and the accepted replacement required keyboard approval. The [paired review guard](paired-guard-linux.json) injects conflicting readings to check refusal. That guard test uses no real third model.

The [panel takeover check](panel-takeover-linux.json) passed four consecutive Linux Chromium runs. A prior run reached the final target without producing the provisional outline needed for the interruption test. The interruption stimulus now inserts a 550 ms gap and checks that the outline is still provisional at the instant the pointer or Stop arrives. The separate continuous correction stimulus is unchanged. A missed intermediate outline remains possible in actual use.

## Pausing within a request

The [endpoint replay](pauses-linux.json) runs Vosk on 144 generated clips. The first three groups below expect one request. “Early” means that Glide ended it before the expected suffix finished. The last group deliberately asks for two different requests. The same audio was used for each setting.

| Outcome | Default | More time for pauses |
| --- | ---: | ---: |
| Early endings in 96 paired clips | 7 | 0 |
| Early endings in 24 longer controls | 21 | 0 |
| Early endings in 12 newly generated repairs and controls | 12 | 0 |
| First turn reached the start of a second independent command in 12 clips | 0 | 12 |
| First turn included the entire second command in 12 clips | 0 | 9 |

The longer setting delays the endpoint in steady noise. Among 46 requests that the default already captured completely, 22 took 600 ms longer and 24 had the same timing. This diagnostic measures the first endpoint only. It cannot establish successful transcription or rejection. The [separate browser check](extended-linux.json) used real local verification with a 1,150 ms pause, declined a late cancellation, and offered only Toolbar in the correction trial. It recorded zero clicks before approval and one after. The setting is optional because two separate instructions can blend together.

## Testing an extra recognizer

The optional [third local model](../../duplex/PAIRED_REVIEW.md) reads the same speech as the usual verifier. The two comparisons run different voices and use different pacing. The six-board table here uses the single-request `ReviewStream`, while the earlier continuous steering table uses `CheckedStream`.

| Linux CPU test | Default correct finals | With Parakeet | Wrong finals in either mode | Controls withheld in each mode |
| --- | ---: | ---: | ---: | ---: |
| Paced eSpeak, three voices | [6/18](voices-linux.json) | [10/18](voices-paired-linux.json) | 0 | 24/24 |
| [Unpaced Flite, six screens](paired-boards-linux.json) | 42/60 | 40/60 | 0 | 60/60 |

The eSpeak run gained three corrections and one direct request with no previously correct target lost. The Flite run gained one request and lost three. Exact transcripts changed from 91/120 to 92/120, and the median processing time per clip went from 2,172 to 2,316 ms. Two controls produced wrong temporary outlines in each mode. The timings exclude real-time playback. The additional verifier stays off by default.

The optional path passed separate [manual journal](paired-manual-linux.json), [manual Vale](paired-manual-vale-linux.json), [automatic Vale](paired-vale-linux.json) and [queue](paired-queue-linux.json) checks. A direct automatic journal request for Toolbar was repeatedly withheld. The correction could pass while that shorter direct request failed. The [Parakeet](screen-parakeet-linux.json) and [Zipformer](screen-zipformer-linux.json) screening tests give each recognizer the entire clip with exact boundaries. They are a model selection aid and cannot stand in for live turns.

### Editable questions

In Live conversation the separate [draft-only mode](../../voice/SETUP.md) never answers an interruption until the user submits it. The [Linux aggregate](parakeet-questions-linux.json) contains 61 generated questions and 32 controls. All controls were withheld. These trials measure transcription of a draft before any edit.

| Generated questions | Exact drafts | Wrong drafts | Withheld |
| --- | ---: | ---: | ---: |
| Original 16 | 15 | 1 | 0 |
| Additional 24 | 21 | 1 | 2 |
| Different sample rate, 12 | 10 | 2 | 0 |
| With noise, 9 | 6 | 0 | 3 |

In the [paced check](parakeet-paced-linux.json), all three interruptions produced exact drafts. The [browser check](parakeet-browser-linux.json) confirmed submission was required. No question in either replay was answered automatically. The historical 10/16 automatic result uses a different decision policy. The draft results cannot establish an improvement in automatic answering or performance on the user's speech.

## File outcomes

The [queue](../../sim/downloads/README.md) tests use a real browser and synthetic documents. In each [Windows](downloads-windows.json) and [Linux](downloads-linux.json) typed run, 12 deliveries resulted in one new file. The other deliveries comprised two late files, eight cancellations and a refused overwrite. The test independently read Weather back from Reports. Both hosts also rejected six changes to reviewed rows.

The [Windows](downloads-voice-windows.json) and [Linux](downloads-voice-linux.json) speech runs superseded an approved Weather transfer with a new spoken request. Neither wrote a file before the replacement approval. Only Calendar appeared after approval. The Linux receipts also contain hashes computed from disk. The Windows receipts report a byte comparison without a digest. These checks operate in temporary folders and cannot establish general browser control.

- [Pointer takeover](pointer-linux.json) cancelled an approved transfer after one CSS pixel of movement inside the page when enabled. [Pause and resume](pause-linux.json) discarded a delayed browser delivery. A new review and approval were required.
- The [Writer handoff](document-linux.json) and [built-in DOCX path](portable-linux.json) created a document from a verified sample after a separate approval. Both refused a replaced source, altered review and existing destination. Stop prevented publication during preparation. [LibreOffice Writer 24.2.7.2](writer-import-linux.json) independently imported six DOCX files made by the built-in path after real browser approvals. All six contained the expected title, Heading 1 style, outline level and body. All twelve original TXT and DOCX files retained their content, identity and modification times. This does not test Microsoft Word or visual layout.
- The [selected originals check](selected-linux.json) copied two temporary files byte for byte after separate approvals. One used a typed correction and one used an explicit row selection for a name containing a cancellation word. The check also covered an unselected name, a changed destination display, a replaced row, edits before and after approval, a conflicting file, a long label and a 375-pixel viewport. The [selected-file speech test](selected-voice-linux.json) superseded a pending copy using generated speech. Only the corrected original was copied. Both runs used generated local originals. The browser received no file body.

The [Linux launcher check](launcher-linux.json) opened all eight panels using a virtual display. Its checks include generated audio, a window stream and the disposable workbench. It did not use a physical microphone.

## Reproduce

Run the commands from the runtime root. The audits use the Python standard library. The paired review audit fails if any required per-host result is missing. The browser runs need Playwright, the [speech setup](../../voice/SETUP.md), FFmpeg with Flite and the model paths below. Add `--edge` to browser checks on Windows. Use the [queue instructions](../../sim/downloads/README.md) for download tests.

```sh
python -B -S eval/audit_downloads.py
python -B -S eval/audit_question_drafts.py
python -B -S eval/audit_voice_transfer.py
python -B -S eval/audit_review_host.py --host linux
python -B -S eval/audit_review_host.py --host both
python -B -S eval/audit_review.py
python -B -S eval/check_review_host.py --group files
python -B -S eval/check_review_host.py --group all --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m sim.downloads.check_writer_import
python -B -m duplex.check_review_pauses --model "$VOSK"
python -B -m native.web_control.check_extended_voice --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m voice.check_parakeet_questions --model "$PARAKEET" --fixtures "$FIXTURES"
python -B -m duplex.check_locator_language
python -B -m duplex.check_locator_unseen
for suite in holdout unseen challenge transfer studio fresh; do
  python -B -m "duplex.check_steer_$suite" --model "$VOSK" --question-model "$WHISPER" --tessdata "$TESSDATA"
done
python -B -m duplex.check_preview_offsets --model "$VOSK"
python -B -m duplex.check_turns --model "$VOSK" --question-model "$WHISPER"
python -B -m native.web_control.check_choices
python -B -m native.web_control.check_manual_voice --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m sim.check_manual_voice_review --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m native.web_control.driver --headless --verify-voice --speech-model "$VOSK" --question-model "$WHISPER"
python -B -m sim.check_voice_review --speech-model "$VOSK" --question-model "$WHISPER"
```
