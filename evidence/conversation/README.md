# Talking over Glide · December 15, 2026

[Use the feature](../../duplex/SESSION.md#talking-over-a-reply) · [Freefall source notes](../../voice/FREEFALL.md) · [Previous experiments](../field/README.md)

The [new transcription comparison](../transcription/README.md) tests changes made after these measurements.

## Attended Windows check

The laptop user enabled audio locally and started each trial. A neutral, synthesized status message played during a green cue. All three spoken attempts generated a playback interruption and one accepted local question each. The participant reported that the speaker went quiet each time. The 44.1 kHz stream reported zero gaps and zero explicit Stop commands. This check never opens an application, sends data to a provider, or performs a desktop action.

| Attempt | Participant heard | Detection estimate | Time from cutoff event to accepted question |
| --- | --- | ---: | ---: |
| 1 | Went quiet | 151 ms | 1,870 ms |
| 2 | Went quiet | 151 ms | 1,648 ms |
| 3 | Went quiet | 151 ms | 1,643 ms |

The estimate includes three qualifying 50 ms input blocks plus estimated worker delay. The physical onset of speech and the last sound at the speaker were not independently measured. The question timing includes the rest of the utterance, the pause before recognition and UI polling. The attended test kept timing, levels, counters and outcomes. No recordings or transcripts were retained. Acceptance does not prove exact words or answer quality.

The [original record](attended-windows.json) has an overall failure. The first silent control recorded “Went quiet” despite no interruption event. The check automatically stopped playback at four seconds, and the participant was uncertain about when speech began. Treat that control as inconclusive. We clarified the question and added an independent check of pending playback at the scheduled stop. In the [silent-only retry](control-windows.json), the speaker continued for 4,014 ms without a trigger, the participant reported hearing speech until the end, and playback was still pending immediately before the scheduled cutoff. The retry does not change the original record.

## Device-free measurements

| Test | Linux | Windows | Scope |
| --- | --- | --- | --- |
| Acoustic onset | [27/27, 0/27 false](activity-linux.json) | [27/27, 0/27 false](activity-windows.json) | Identical synthetic inputs, including weak speech, an echo path change, clicks, hum and plucked chords. Median onset to trigger was 160 ms on the input clock, range 120–230 ms. |
| Playback with no recognized words | [15/15](yield-linux.json) | [15/15](yield-windows.json) | Zero job stops. No false silence in six speaker-only controls, including the previously failing moving echo. This subset overlaps the activity suite. |
| Conversation | [Two rates](dialog-linux.json) | [Two rates](dialog-windows.json) | Simulated input and output at 16 and 44.1 kHz. A synthetic unaddressed question interrupted real OS speech synthesis and produced one new answer containing the test label from OCR. Output cancellation was sampled every 50 ms. |
| Local Qwen with keyword verifier | [Two rates](gguf-linux.json) | [Two rates](gguf-windows.json) | The follow-up ran through the installed GGUF. The answer included the visible label in both trials per platform. |
| Browser interaction | [Chromium](room-linux.json) | [Edge](room-windows.json) | Operated the actual controls using generated window pixels, a simulated microphone and a simulated speaker. Verified default mode, user selection, audio cutoff, accepted question, answer from visible text, Escape and capture shutdown. |

A repeated Edge simulation initially missed a cutoff. In a separate regression test the worker rejected an onset two milliseconds after the previous output buffer ended, even though more output was queued. This reproduced a plausible cause. The failing Edge run did not measure that interval. Glide now allows up to 50 ms between callbacks when the exact reply is still current, the captured block coincides with playback and the last buffer has not been sent. [Chromium](repeat-linux.json) and [Edge](repeat-windows.json) each passed four subsequent runs.

In the [Linux transcription sweep](questions-linux.json), four synthetic speakers each asked four questions. All 16 triggered speech detection. The selected 500 ms buffer produced 10 exact questions and six rejections. A one-second alternative produced 10 exact questions, one incorrect question and five rejections. These short English fixtures measure a limited vocabulary and speaker set. Nearby people can also interrupt. Keep manual Stop available.

The first integrated run missed the start of a synthetic question. On Linux, building the initial armed recognizers with a cold keyword verifier took 1.24 seconds, exceeding the 800 ms input queue. A subsequent build took 62 ms. We moved keyword model loading ahead of live capture. The test harness also keeps native bindings loaded between rates to avoid duplicate type registration.

The physical check preceded the final callback timing and startup changes. The [old spoken Stop results](../field/README.md) still apply to task cancellation.

## Reproduce

From the runtime root, use the [voice dependencies](../../voice/SETUP.md), preview browser and English Tesseract setup. Substitute paths for the model and tessdata directories. Use FFmpeg with Flite for the question sweep. The first command only checks the stored reports.

```sh
python -B -S eval/audit_conversation.py
python -m voice.check_activity
python -m voice.check_yield
python -m voice.check_questions --model VOSK
python -m duplex.check_conversation --model VOSK --tessdata TESSDATA
python -m duplex.check_room_conversation --model VOSK --tessdata TESSDATA --repeat 4
```

Add `--edge` to the browser test on Windows. Add `--gguf QWEN --planner-python PYTHON --spotter-model SHERPA` to the conversation test for local model inference and keyword verification. The simulator uses isolated synthetic near-end speech and real synthesized output through separate callbacks. Echo mixtures are measured in the acoustic tests.

For attended trials, run `python -m voice.conversation_check --model VOSK` and enable audio locally. Use `--control-only` for a single four-second silent check. Press Escape to close.
