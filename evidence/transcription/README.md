# Follow-up transcription · December 15, 2026

[Use Live conversation](../../duplex/SESSION.md#talking-over-a-reply) · [Previous checks](../conversation/README.md) · [Offline verifier setup](../../voice/SETUP.md#optional-question-verifier)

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

Run the following from the runtime root. Only the first command uses solely the saved reports and Python's standard library. It recalculates the outcome labels and totals, checks the baseline source digest and compares the reported hashes of individual clips. It cannot authenticate a capture or reconstruct its audio.

```sh
python -B -S eval/audit_transcription.py
git show 245220c:voice/followup.py > /tmp/glide-original.py
python -m voice.bench_questions --model VOSK --baseline /tmp/glide-original.py --write-fixtures questions.zip --output paired.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --output single.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --question-model ggml-base.en-q5_1.bin --output whisper.json
python -m voice.bench_questions --model VOSK --fixtures questions.zip --question-model ggml-base.en-q5_1.bin --cross-check --output crosscheck.json
python -m voice.check_questions --model VOSK
python -m duplex.check_room_conversation --model VOSK --tessdata TESSDATA --question-model ggml-base.en-q5_1.bin --repeat 3
python -m duplex.check_conversation --model VOSK --tessdata TESSDATA --gguf QWEN --planner-python PYTHON --spotter-model SHERPA
```

Replace the model, interpreter and OCR paths with local paths. The baseline comparison requires the historical Git revision. Only pass a trusted Python file to `--baseline`, which imports it. For a cross-machine comparison on identical audio, copy the generated ZIP and use `--fixtures` on both machines. The archive contains only generated PCM and prompt metadata. Add `--edge` to the browser command on Windows.

For an attended check use `python -m voice.conversation_check --model VOSK --score-questions`. It requires local consent and displays three scripted questions. It compares words locally, ignoring capitalization and punctuation, and records only match flags, timing, levels and outcomes. A complete pass also requires audible cutoff reported by the participant, no Stop and zero capture gaps.

## Integrated device-free tests

The final browser sequence passed three times in [Chromium on Linux](review-linux.json) and three times in [Edge on Windows](review-windows.json). Each trial used generated window pixels and simulated audio devices. It checked opt-in, speaker interruption, a recognized follow-up, a visible label from OCR, editing, discard, local resubmission, a simulated uncertain suggestion with zero automatic submissions, and Escape cleanup. The browser runs used the optional Whisper model.

An [earlier Edge batch](correction-early-windows.json) with Zipformer timed out once in three attempts. It recorded no stage. The updated harness records a stage for failures and remembers the microphone-ready event even if another status immediately replaces it. It allows 20 seconds for startup, previously 10, and 60 seconds for the whole test, previously 42. The original timeout remains unexplained.

Local Qwen with the Stop keyword verifier and default question recognizer passed at 16 and 44.1 kHz on [Linux](gguf-linux.json) and [Windows](gguf-windows.json). Each test interrupted a synthesized reply, accepted exactly one question and produced an answer containing the visible label. Simulated cancellation was observed at 180 ms, sampled at 50 ms intervals. These values cannot measure a physical speaker or microphone. One earlier Windows attempt failed the 12-second readiness deadline. With startup measured separately and a 35-second readiness budget, the final Windows runs took 2.23 and 2.17 seconds to become ready. This does not establish a worst-case startup time.
