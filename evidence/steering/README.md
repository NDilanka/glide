# Measuring spoken corrections and pointer control

Development checks on December 16, 2026. Publication is on hold. These results cover a read-only viewer, an independent browser fixture and small English speech samples. They establish no direct comparison to Skydive.

## Start with the physical result

The [first Windows microphone session](guided-windows.json) detected speech in three of three attempts. The participant reported reading each sentence once on green. The original local steering path got **0/3 exact transcriptions, 0/3 final targets, two incorrect targets and one abstention**. The [synthetic browser rehearsal](guided-synthetic-linux.json) matched all three. Elapsed times start at the green cue, including human response time. Prior trials in [Live conversation](../transcription/README.md) used other prompts and a separate microphone path.

For a second session the participant reviewed the recognized words before choosing to share the scripted results. Each decoder received the same 5.5 seconds of in-memory Windows microphone input per prompt. With ordinary endpointing, local Vosk finalized two correct labels and had no endpoint for the correction by the end of capture. With the full window, the scene-biased transcript named the right final label three times. OCR-conditioned small.en returned two correct targets and declined the third. Its last question referred to the intended label but changed the request. Only two of three matched the expected words in each full-window transcription. No audio or recognized text is included here.

The second run shows why separating endpoint detection, recognition and label selection matters. It cannot recover the original failed audio. It also cannot qualify a new decision rule retroactively.

## Independent confirmation

In the [updated Windows microphone session](checked-physical-windows.json), the participant enabled the microphone three times. Glide matched **two of three transcripts exactly and selected two of three correct targets**, redirected from the first label to the corrected target in the second trial, and abstained on the third. There were no incorrect final selections or timeouts. The three first previews appeared after 2,763, 2,194 and 2,498 ms from the respective cues. Both correct selections took roughly four to five seconds from the cue. These are separate utterances from one session with one person. The evidence does not isolate which change helped or establish reliability.

The updated local mode separates a tentative preview from a final label, waits for speech to settle and checks a completed request against an independent Whisper reading. With base.en, the final synthetic guided run matched **3/3 exact prompts and 3/3 targets** on [Linux](checked-synthetic-linux-base-final.json) and [Windows](checked-synthetic-windows-base-final.json). The correction redirected the preview on both. Before a refinement to handling agreement across a repaired phrase, the same base configuration passed [Linux](checked-synthetic-linux-base.json) and [Windows](checked-synthetic-windows-base.json). The earlier small.en configuration matched all three transcripts on each machine but selected [3/3 on Linux](checked-synthetic-linux-small.json) and [2/3 on Windows](checked-synthetic-windows-small.json). It declined one Windows correction. These are different runs on a three-sentence script. They do not rank general-purpose accuracy.

Reproduce the updated guided exercise by adding `--question-model BASE_BIN` to the `--attended` command below. Exact-word scoring ignores capitalization and punctuation. Timing includes the time waiting for spoken input, plus decoding. A suggested target is scored separately from a final match.

## Synthetic measurements

Both operating systems ran the same scripts. Each paired decoder test uses identical audio for its two decoders on that host. The recorded PCM and PNG hashes differ across hosts, so the cross-platform samples use the same scripts with different underlying bytes. Results are development fixtures with overlapping prompts and four synthesized voices. The scored target is the label after a correction. A preview of the initial requested label before a correction is expected.

| Check | Linux Chromium | Windows Edge |
| --- | --- | --- |
| Paced Vosk and OCR, four repairs and 12 missing, duplicate or negated controls | [16/16](paced-linux.json) | [16/16](paced-windows.json) |
| Wrong preview turns and wrong final labels in that replay | 0 and 0 | 0 and 0 |
| Median first meaningful preview from padded audio start, four repairs | 1,482 ms | 1,471 ms |
| Median final highlight from padded audio start, four repairs | 3,398 ms | 3,397 ms |
| Playback through a browser-generated microphone and shared-window stream | [15 checks](panel-linux.json) | [15 checks](panel-windows.json) |
| Follow a relocated label within eight source pixels | [12/12](motion-linux.json) | [12/12](motion-windows.json) |
| Rejected late positions and successful in-motion keyboard pauses | 12 and 12 | 12 and 12 |
| Median / p95 from scene change to first virtual pointer motion | 634 / 646 ms | 637 / 941 ms |
| Median / p95 to arrive at the label | 1,237 / 1,296 ms | 1,265 / 1,558 ms |
| Median / p95 from scripted key dispatch to observed pause | 5.3 / 9.0 ms | 8.8 / 32.2 ms |
| Clicks on the source or preview in motion trials | 0 | 0 |

The motion fixture renders randomized labels in another tab. The application receives pixels and the scorer uses independent layout geometry. This includes the 200 ms sampling schedule and stability wait. Each platform ran 12 trials, so the nearest-rank p95 is the slowest trial. Keyboard timing measures browser automation and observation, excluding physical keyboard hardware. The browser checks include typed handoff, a reference to the last target, note rendering, display refusal, sharing loss, interruption and manual resume.

The separate [matched browser harness](../../eval/matched/README.md) permits the existing color-target adapter to click inside a disposable page. [Linux retest](matched-linux.json) passed three appearances, three relocations and three cancellations, with zero stray or late clicks. The six positive selections had median 47.05 ms and p95 93.5 ms from the visible cue. This is a specialized detector, distinct from voice steering and general multimodal inference.

## What the comparison actually measures

| Paired decoder and score | [Linux](comparison-linux.json) | [Windows](comparison-windows.json) |
| --- | --- | --- |
| Vosk, repaired target via common resolver | 16/16 | 16/16 |
| Original base.en, repaired target via same resolver | 11/16 | 12/16 |
| Vosk, exact normalized words across all 40 | 30/40 | 30/40 |
| Original base.en, exact normalized words across all 40 | 31/40 | 30/40 |

The 40 clips include 16 repairs, eight simple requests and 16 controls. The recognizer with visible vocabulary gets all 24 requested targets and emits none on the 16 controls. Exact wording counts the controls too. The historical DirectQuestion gate is tuned for questions during speech playback. Its auto-release count is separate from target inference on its raw transcript. These trials do not measure physical speaker interruption.

A separate Linux pass supplied only the OCR vocabulary as context to each Whisper model. [Base English](verify-base-linux.json) produced 35/40 exact transcripts and 18/24 requested targets. [Small English](verify-small-linux.json) produced 32/40 and 16/24. Neither emitted a wrong final or chose a target on the controls. Rejections are misses on positive trials. Both passes have matching PCM and image hashes with the paired Linux run. These are standalone decoder scores.

## Combined streaming decisions

The initial two-model replay on [Linux](confirmed-initial-linux.json) and [Windows](confirmed-initial-windows.json) accepted 16 and 17 of the 24 positive requests, respectively. In several synthesized corrections the free-vocabulary decoder spelled “no” as “know” in “no I mean”. The resolver now permits this spelling in that supplementary reading only when an explicit repair is already established and the visible labels appear in matching order. This adjustment followed the attended session. It has only synthetic evidence.

On the same audio hashes within each platform, both [Linux](confirmed-linux.json) and [Windows](confirmed-windows.json) then returned **20/24 correct final targets**, declined four requests and rejected all 16 controls. These include 13/16 correct repairs and 7/8 simple requests. Both matched 35/40 exact transcripts and issued no wrong final labels. This unpaced replay tests the decision after streaming blocks through the provider. It includes neither full browser timing nor a new speaker. The added check costs coverage on this fixture compared with Vosk alone. It remains an explicit option.

## Reproduction

Use [the panel environment](../../duplex/STEERING.md), FFmpeg with the Flite filter and the pinned local Whisper model. Replace the uppercase placeholders. Add `--edge` to the browser checks on Windows.

```sh
python -B -m duplex.check_steering --model VOSK_DIR --tessdata TESSDATA
python -B -m duplex.steer --model VOSK_DIR --tessdata TESSDATA --verify
python -B -m duplex.steer --model VOSK_DIR --tessdata TESSDATA --verify --attended
python -B -m duplex.check_steer_motion --tessdata TESSDATA
python -B -m duplex.check_steering_comparison --model VOSK_DIR --question-model BASE_BIN --tessdata TESSDATA
python -B -m duplex.check_steer_verify --question-model BASE_BIN --tessdata TESSDATA
python -B -m duplex.check_confirmed_steering --model VOSK_DIR --question-model BASE_BIN --tessdata TESSDATA
python -B -m eval.matched --verify --repeats 3 --output matched-new.json
python -B -m duplex.check_openai_stream
python -B -S -m eval.audit_steering
```

The OpenAI loopback on [Linux](openai-loopback.json) and [Windows](openai-loopback-windows.json) and MiniCPM protocol tests use scripted peers. A real OpenAI request requires the explicit billable `--hosted-synthetic` option and a private key. The offline audit checks 14 reports covering paired comparisons, two-model replays, paced trials, motion runs, panel runs, OpenAI loopback and two physical checks. Passing the audit describes evidence integrity and includes unsuccessful trials. It can recompute the paired totals from individual rows and check aggregate consistency in other reports. It cannot independently reconstruct the raw audio or timings.

For a physical test remove `--verify` from the guided `--attended` command. Enable the microphone separately for each prompt. A distinct opt-in diagnostic, `python -B -m duplex.check_steer_diagnostic --model VOSK_DIR --tessdata TESSDATA --question-model SMALL_BIN`, shows recognized speech locally and prints reviewed words to the invoking terminal only after selecting Share. Close it to discard. Do not redirect that output to a log or commit it. No physical recording is needed to reproduce the synthetic tests.
