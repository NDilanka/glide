# Follow-up transcription · December 15, 2026

[Use Live conversation](../../duplex/SESSION.md#talking-over-a-reply) · [Previous checks](../conversation/README.md) · [Offline verifier setup](../../voice/SETUP.md#optional-question-verifier)

## Direct questions

The experimental `--direct-questions` mode uses a single local Whisper transcription for an interruption. Vosk still listens for commands. This removes a live Vosk question decoder that competed for processing time with Stop. The [bounded capture buffer](../../voice/CAPTURE.md) can now absorb a longer stall while a direct question is pending. A device gap still invalidates the question. These changes address two observed failure modes. The old physical trials contain no audio, so we cannot reconstruct every miss.

The decoder receives audio with up to 500 ms of preceding sound. It waits for about 600 ms of quiet or a steady low background level, keeps the last 200 ms of that pause, removes DC offset and applies up to 8× gain. It declines clips over four seconds. The expected text is used only by the scorer. No prompt or question list goes to Whisper.

After filtering commands and reported speech, the decoder checks the wording and score of a descriptive question. A negation or a missing or low score requires review. The 0.80 cutoff on Whisper's geometric mean token probability is a heuristic selected after inspecting Linux replays. It is not a calibrated estimate of accuracy. The 16 kHz set is development data.

| Frozen 16 kHz replay | Exact automatic | Wrong automatic | No automatic answer | Exact drafts | Wrong drafts |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Windows cross-check](crosscheck-windows.json) | 17/40 | 1 | 22 | 10 | 6 |
| [Windows direct without score filter](direct-initial-windows.json) | 28/40 | 8 | 4 | 0 | 0 |
| [Windows direct with review](direct-windows.json) | 27/40 | 3 | 10 | 1 | 5 |
| [Linux cross-check](crosscheck-linux.json) | 20/40 | 1 | 19 | 8 | 5 |
| [Linux direct without score filter](direct-initial-linux.json) | 28/40 | 7 | 5 | 0 | 0 |
| [Linux direct with review](direct-linux.json) | 27/40 | 2 | 11 | 1 | 5 |

Drafts are a subset of unanswered questions. Each platform reused its own frozen clips. With review enabled, Windows matched 13/16 original and 14/24 additional questions. Linux matched 14/16 and 13/24. Both mistook “red badge” for “red bench”. Windows also transcribed “time” as “tie in”. None of the 20 controls per platform triggered an answer or draft. These results show why direct mode remains optional.

On a separate 44.1 kHz set, [Windows](../generalization/direct-windows.json) matched 9/12 questions automatically and offered three exact drafts. [Linux](../generalization/direct-linux.json) matched 8/12 automatically, answered one incorrectly and offered two exact drafts and one incorrect draft. No control produced an answer or draft in 12 attempts per platform. The corresponding cross-check runs matched [4/12 on Windows](../generalization/strict-windows.json) and [3/12 on Linux](../generalization/strict-linux.json) with no incorrect automatic answers.

The paced 44.1 kHz check matched all three questions without gaps on [Windows](../generalization/paced-direct-windows.json) and [Linux](../generalization/paced-direct-linux.json). Three simulated conversations passed in [Edge](../generalization/room-direct-windows.json) and [Chromium](../generalization/room-direct-linux.json). The local Qwen path with the keyword verifier also passed at 16 and 44.1 kHz on [Windows](../generalization/gguf-direct-windows.json) and [Linux](../generalization/gguf-direct-linux.json). All of these trials used synthetic devices.

### Attended Windows direct check

In a physical 44.1 kHz Windows microphone check, the participant reported that playback went quiet on all three scripted attempts. Direct mode **accepted one exact question and rejected two**. The decoder's words differed from the prompt on both rejected trials. There were zero drafts, capture gaps or explicit Stop events. The run failed the spoken-question check. [Saved physical trial](attended-direct-windows.json)

| Scripted prompt | Estimated detection | Time from yield to result | Decoder matched prompt | Automatic result |
| --- | ---: | ---: | --- | --- |
| What is on the screen? | 152 ms | 1,867 ms | Yes | Accepted exact wording |
| Where is the menu? | 154 ms | 1,595 ms | No | Rejected |
| Can you read the text? | 152 ms | 1,832 ms | No | Rejected |

### Continuous background noise

A stress test used the same three synthetic questions with peak 50 ms speech levels of −29 dBFS and seeded broadband noise at −55, −50 and −45 dBFS. The [earlier Linux decoder](../generalization/noise-prior-linux.json) found an endpoint in only 3/9 cases. At the two higher noise levels it waited until timeout in every trial. The updated rule also recognizes 12 consecutive frames below 24% of peak speech RMS when the quietest frame exceeds 70% of the loudest in that interval. It does not remove noise from the recording.

The [new Linux test](../generalization/noise-direct-linux.json) passed all nine clips to Whisper on identical PCM. Five were exact automatic transcripts and one produced an incorrect draft. Three had no accepted wording. On [Windows](../generalization/noise-direct-windows.json), Whisper processed all nine clips and matched six automatically. It missed the third scripted question at every noise level. Finding the end of speech did not resolve all transcription errors.

### Larger local model

The paced replay uses the actual speech worker with synthetic devices and 50 ms polling. An [initial small.en run](../generalization/paced-small-before-linux.json) found no accepted questions in three attempts despite zero device or capture queue gaps. After the decoder had already collected its clip, incoming silence filled the separate two-second question queue and invalidated that pending result. Another interruption could then arrive while the previous native call was finishing.

[Sealing the completed input](../../voice/followup_worker.py) fixes that overflow. The command listener still receives the rest of the audio. A [regression test](../../voice/test_followup_worker.py) delivers twice the queue capacity during a stalled model call, then checks normal completion and cancellation separately. With 384 encoder context units, [three questions then matched](../generalization/paced-small-linux.json) after 5.40–5.75 s from interruption. This fits the live session's nine-second limit and misses the attended check's five-second limit. Neither limit was changed.

A [shorter 256-unit encoder window](../generalization/paced-small-short-linux.json) reduced the three delays to 3.95–4.10 s. It also scored [8 exact and 3 incorrect](../generalization/small-short-linux.json) across the separate 12 questions, compared with [10 exact and 2 incorrect](../generalization/small-linux.json) at 384. All 12 controls were rejected in both runs. We kept the 384 setting. On this Linux CPU, [base.en](../generalization/paced-direct-linux.json) was faster at 2.25–2.60 s.

The [Windows small.en replay](../generalization/paced-small-windows.json) gave three exact automatic transcripts in 3.40–3.60 s, compared with 1.85–2.10 s for [base.en](../generalization/paced-direct-windows.json). The noise trials with small.en matched [6/9 on Windows](../generalization/noise-small-windows.json) and [5/9 on Linux](../generalization/noise-small-linux.json), both unchanged from base.en. In addition Windows offered one exact draft and Linux offered two. On both platforms the third question still had no answer or draft at −50 and −45 dBFS.

On the [12 other Windows questions](../generalization/small-windows.json), small.en matched 11 automatically and changed “which checkbox is empty” to “which check boxes are empty”. None of the 12 controls triggered an answer or draft. Base.en returned nine exact automatic transcripts and three correct drafts. The extra automatic responses therefore came with a new error and a longer wait.

Repeat the paced and generalization commands below with `ggml-small.en-q5_1.bin` to compare models.

#### Attended Windows small.en check

In a 44.1 kHz Windows microphone check using small.en, the participant heard playback go quiet on all three scripted attempts. The decoder **accepted one exact question and rejected two**, with zero drafts, capture gaps or explicit Stop events. Results appeared 2.92–3.19 s after yield. Both rejected readings received the `other` mismatch flag. The run failed the spoken-question check. [Saved physical trial](attended-small-windows.json)

Each attended run used a fresh reading of the same three scripted prompts. The small.en run covers one participant, and the check discarded audio and recognized words. The saved flags identify the two mismatches while leaving their wording and cause unresolved. [Boundary flags](../../voice/CAPTURE.md)

## Attended Windows check

In the [first scored check](attended-windows.json), one participant read the three displayed questions during playback. The default local Vosk pipeline ran at 44.1 kHz with no optional question verifier. The participant reported that the speaker went quiet on all three trials. **One question matched exactly and two were rejected.** No incorrect wording was accepted. There were no reported input gaps or explicit Stop events.

| Scripted prompt | Estimated detection | Time from yield to result | Local comparison |
| --- | ---: | ---: | --- |
| What is on the screen? | 152 ms | 1,409 ms | Exact |
| Where is the menu? | 153 ms | 1,640 ms | Rejected |
| Can you read the text? | 152 ms | 2,835 ms | Rejected |

The prompts are the predefined test script. The check discards speech and recognized text. Detection estimates include three 50 ms input blocks plus estimated worker delay. They do not measure the last audible sound. Times to result include remaining speech, endpoint detection, decoding and interface polling. These three trials cannot estimate performance for other speakers. The earlier [unscripted Windows check](../conversation/README.md) measured acceptance without comparing words.

The failed trials did produce recognition outcomes before the five-second follow-up deadline. The first report cannot distinguish incorrect decoding from correct words rejected by the acceptance rules. Subsequent scored checks compare the first decoder's words and confidence status locally. If an optional second recognizer is configured, the check can also compare its independent wording on the same short endpoint. This extra comparison occurs after the normal decision and may add time. Only match and confidence flags are added to the report. No expected prompt enters a decoder.

In the [attended side-by-side comparison](attended-comparison-windows.json) on Windows, the participant reported three audible cutoffs. Detection estimates were 153, 152 and 163 ms. The original acceptance policy yielded **one exact automatic question, one wrong automatic question and one rejection**. Vosk matched 1/3 and the independent Whisper read matched 2/3. This check predates cross-check mode.

| Prompt | Vosk exact | Whisper exact | Original decision |
| --- | --- | --- | --- |
| What is on the screen? | No, high confidence | Yes | Accepted wrong wording |
| Where is the menu? | No | No | Rejected |
| Can you read the text? | Yes | Yes | Accepted exact wording |

The second question had one full input queue and a maximum worker interval of 1,048 ms. No device overflow was reported. The report cannot tell whether the gap affected recognition. The audio and words were discarded, so we cannot replay the human trials under the new policy. See [worker measurements and the new question set](../generalization/README.md).

### Attended Windows cross-check

In the [next physical run](attended-crosscheck-windows.json), the same participant reported that playback stopped on all three attempts. **No automatic transcript or review draft was returned.** The estimated onset delays were 157, 157 and 158 ms. This fails the spoken question test. We keep cross-checking opt-in.

| Prompt | Queue gaps | Longest worker interval | Result from yield | Comparison |
| --- | ---: | ---: | ---: | --- |
| What is on the screen? | 2 | 1,063 ms | 3,655 ms | No score available |
| Where is the menu? | 0 | 791 ms | 2,525 ms | Both recognizers differed from the prompt |
| Can you read the text? | 3 | 1,210 ms | 3,878 ms | No score available |

All five gaps came from a full queue. The device reported no overflow. No score was recorded for questions one and three, so they cannot be classified as incorrect words from either recognizer. A gap invalidates pending speech. The [silent-block benchmark](../generalization/README.md#time-spent-on-the-first-audio-block) measured the first block after a turn change. It did not predict the longest interval during continuous capture.

## Exact words in synthetic speech

The original Linux sweep scored 10/16 exact. Running that same two-buffer script with the changed recognizer produced [14/16 on Linux](legacy-linux.json) and [12/16 on Windows](legacy-windows.json) at the production 500 ms buffer. These are four English questions in four synthetic voices. A word-for-word match is stricter than triggering playback interruption or recognizing that someone asked a question.

In the primary comparison, both decoders received the same audio on each machine. We alternated which decoder ran first on successive trials. The baseline is the decoder from commit `245220c`. The candidate uses the default local Vosk model and a second reading of short uncertain endpoints at 95% speed. Each row counts the full set of questions, including rejects.

| Paired replay | Baseline exact | New exact | New wrong wording | New rejected |
| --- | ---: | ---: | ---: | ---: |
| [Linux, original](paired-linux.json) | 10/16 | 13/16 | 0 | 3 |
| [Windows, original](paired-windows.json) | 11/16 | 12/16 | 0 | 4 |
| [Linux, additional questions](paired-linux.json) | 6/24 | 8/24 | 2 | 14 |
| [Windows, additional questions](paired-windows.json) | 6/24 | 8/24 | 2 | 14 |

All 40 questions triggered voice activity on each platform. Each decoder accepted zero of the 20 controls on each platform. The 18 spoken controls include Stop phrases, commands and conversation. Silence and a steady tone did not trigger speech activity. These controls test question acceptance. They do not establish that a Stop command will be recognized by the separate command listener.

The [60-case corpus](../../voice/bench_questions.py) adds 24 distinct questions and 20 controls to the original 16. The additional questions were held back from the initial decoder work. They are now a regression set. FFmpeg with Flite generated audio independently on each machine at 16 kHz. Only 16 of the 60 PCM hashes were identical across platforms. We compare within each machine. Independent native decoder runs can also give different results when other decodes are interleaved. The [Linux candidate-only replay](single-linux.json) scored 14/16 and 7/24. The data do not justify a single accuracy percentage for human speech.

The median decision point on the audio timeline stayed at 1.85 seconds after detected onset for the original prompts and 2.8 seconds for the additional questions. Median decoder compute on the additional questions rose from 801 to 969 ms on Linux and 1,165 to 1,313 ms on Windows. These are offline timings. The live session moves recognition off the Stop listener, bounds queued audio to 40 frames of 50 ms each, and discards an interrupted or incomplete capture. A Stop result on the same frame takes priority. [Worker tests](../../voice/test_followup_worker.py) exercise late results, a stalled recognizer and a real Vosk Stop fixture.

## Optional second models

Zipformer made no difference to automatic transcripts across all 60 cases when compared with the separate Linux candidate-only and Windows paired candidate runs. See [Linux](verified-linux.json) and [Windows](verified-windows.json). These two captures predate the manual suggestion field. Neither verifier is enabled by default.

The optional local Whisper model runs on uncertain question endpoints of at most four seconds. The [Linux replay](whisper-linux.json) automatically matched 14/16 original and 8/24 additional questions. The [Windows replay](whisper-windows.json) matched 12/16 and 8/24. On each platform two of the additional questions were accepted with wrong wording. No controls produced an answer or a suggestion. In addition to the automatic answers, each platform produced seven review suggestions. On Linux four additional questions had exact suggestions. On Windows one original and three additional questions had exact suggestions. Three suggestions on each machine were wrong.

**Review wording** opens an editable local draft. **Ask locally** explicitly starts a new turn. Suggestions do not count as automatic answers. A separate field keeps corrections out of the remote preview. The browser tests inject a suggestion to exercise the review controls deterministically. The decoder tests above measure actual suggestions.

## Optional cross-check

These replays use the same frozen 16 kHz clips as each platform’s earlier comparison. Each row counts exact and incorrect automatic transcripts separately from drafts requiring manual review.

| Cross-check replay | Exact automatic | Wrong automatic | No automatic answer | Exact draft | Wrong draft |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Linux, original](crosscheck-linux.json) | 13/16 | 0 | 3 | 2 | 0 |
| [Windows, original](crosscheck-windows.json) | 10/16 | 0 | 6 | 3 | 1 |
| [Linux, additional](crosscheck-linux.json) | 7/24 | 1 | 16 | 6 | 5 |
| [Windows, additional](crosscheck-windows.json) | 7/24 | 1 | 16 | 7 | 5 |

Both platforms accepted “red bench” for “red badge”. No control produced an automatic answer or a draft. On Windows the earlier optional Whisper policy accepted 12/16 original questions exactly. Requiring agreement dropped that to 10/16. Cross-checking remains opt-in. The [separate 44.1 kHz comparison](../generalization/README.md) explores the same trade-off on different questions.

## Reproduce

Run the following from the runtime root. The first two commands use only saved reports, source files and Python's standard library. Together they recalculate the outcome labels and totals, check the baseline source digest and compare the reported hashes of individual clips. They cannot authenticate a capture or reconstruct its audio.

```sh
python -B -S eval/audit_transcription.py
python -B -S eval/audit_direct_questions.py
git show 245220c:voice/followup.py > /tmp/glide-original.py
python -m voice.bench_questions --model VOSK --baseline /tmp/glide-original.py --write-fixtures questions.zip --output paired.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --output single.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --question-model ggml-base.en-q5_1.bin --output whisper.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --question-model ggml-base.en-q5_1.bin --cross-check --output crosscheck.json
python -m voice.check_direct_questions --question-model ggml-base.en-q5_1.bin --fixtures questions.zip --output direct.json
python -m voice.check_generalization --model VOSK --question-model ggml-base.en-q5_1.bin --direct-questions --output direct-44.json
python -m voice.check_capture_load --model VOSK --question-model ggml-base.en-q5_1.bin --direct-questions --fixtures questions.zip --rate 44100
python -m voice.check_question_noise --question-model ggml-base.en-q5_1.bin --fixtures questions.zip
python -m voice.check_questions --model VOSK
python -m duplex.check_room_conversation --model VOSK --tessdata TESSDATA --question-model ggml-base.en-q5_1.bin --repeat 3
python -m duplex.check_conversation --model VOSK --tessdata TESSDATA --gguf QWEN --planner-python PYTHON --spotter-model SHERPA
```

Replace the model, interpreter and OCR paths with local paths. The baseline comparison requires the historical Git revision. Only pass a trusted Python file to `--baseline`, which imports it. For a cross-machine comparison on identical audio, copy the generated ZIP and use `--fixtures` on both machines. The archive contains only generated PCM and prompt metadata. Add `--edge` to the browser command on Windows.

For the direct-mode browser and GGUF checks, include `--question-model ggml-base.en-q5_1.bin --direct-questions` on each command. For the live direct check run `python -m voice.conversation_check --model VOSK --question-model ggml-base.en-q5_1.bin --direct-questions --score-questions`. Version 6 adds the model family and boundary-omission category to the decoder match, automatic result and any draft. A missing decoder score means the check could not compare words.

For an attended default check use `python -m voice.conversation_check --model VOSK --score-questions`. It requires local consent and displays three scripted questions. It compares words locally, ignoring capitalization and punctuation, and records only match flags, timing, levels and outcomes. A complete pass also requires audible cutoff reported by the participant, no Stop and zero capture gaps.

### Comparing the same microphone clip locally

For diagnosis with a verified Whisper model, append `--compare-questions` to the scored direct check above. After microphone closure, the tool compares the original clip with 250 ms padding, two playback rates and a longer model context. No expected phrase is passed to a decoder. Results are diagnostic only and never change the first-attempt score. Each of the three clips stays in memory for this comparison and is discarded when the check ends.

By default the comparison emits flags, confidence scores and timings. The optional `--show-test-words` flag displays an unchecked consent box. Selecting it before enabling audio puts recognized text in the report, including any nearby speech that was recognized. Keep such output private. Comparison output is separate from the ordinary attended evidence schema. Do not put diagnostic transcripts in the repository.

## Integrated device-free tests

The final browser sequence passed three times in [Chromium on Linux](review-linux.json) and three times in [Edge on Windows](review-windows.json). Each trial used generated window pixels and simulated audio devices. It checked opt-in, speaker interruption, a recognized follow-up, a visible label from OCR, editing, discard, local resubmission, a simulated uncertain suggestion with zero automatic submissions, and Escape cleanup. The browser runs used the optional Whisper model.

An [earlier Edge batch](correction-early-windows.json) with Zipformer timed out once in three attempts. It recorded no stage. The updated harness records a stage for failures and remembers the microphone-ready event even if another status immediately replaces it. It allows 20 seconds for startup, previously 10, and 60 seconds for the whole test, previously 42. The original timeout remains unexplained.

Local Qwen with the Stop keyword verifier and default question recognizer passed at 16 and 44.1 kHz on [Linux](gguf-linux.json) and [Windows](gguf-windows.json). Each test interrupted a synthesized reply, accepted exactly one question and produced an answer containing the visible label. Simulated cancellation was observed at 180 ms, sampled at 50 ms intervals. These values cannot measure a physical speaker or microphone. One earlier Windows attempt failed the 12-second readiness deadline. With startup measured separately and a 35-second readiness budget, the final Windows runs took 2.23 and 2.17 seconds to become ready. This does not establish a worst-case startup time.
