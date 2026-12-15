# Checking spoken questions with two local recognizers

In Live conversation, `--question-model PATH --cross-check` requires agreement before an interrupted reply can lead to an automatic answer. It also applies when the first recognizer is confident. An eligible disagreement can become an editable draft. **Ask locally** submits it. The recognizers receive audio only. Neither gets an expected prompt. The experiment uses Vosk small US English 0.15 and Whisper base.en Q5_1. See [setup](../../voice/SETUP.md#optional-question-verifier) and the [physical Windows comparison before this change](../transcription/README.md#attended-windows-check).

## Twelve new questions per platform

Four synthetic voices each spoke three different questions and three controls at 44.1 kHz. All 24 phrases differ from the [earlier 60 cases](../transcription/README.md). Each mode received identical samples within its platform. The audit checks every clip digest, the source hashes, the model identities and the counts. These prompts are now regression cases.

| Platform and mode | Exact automatic | Wrong automatic | No automatic answer | Exact draft | Wrong draft | Median decoder time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Windows, a19d9c7](baseline-windows.json) | 4 | 5 | 3 | 1 | 0 | 1,270 ms |
| [Windows, ordinary](current-windows.json) | 4 | 5 | 3 | 2 | 0 | 2,422 ms |
| [Windows, cross-check](strict-windows.json) | 4 | 0 | 8 | 7 | 0 | 2,819 ms |
| [Linux, a19d9c7](baseline-linux.json) | 3 | 5 | 4 | 1 | 0 | 767 ms |
| [Linux, ordinary](current-linux.json) | 3 | 5 | 4 | 3 | 0 | 907 ms |
| [Linux, cross-check](strict-linux.json) | 3 | 0 | 9 | 7 | 1 | 1,827 ms |

Drafts are a subset of cases with no automatic answer. All six runs had zero answers or drafts for the twelve controls. Cross-checking cost more compute and retained the same number of exact automatic answers here. The system can still make mistakes when recognizers agree. In the [larger Linux replay](../transcription/crosscheck-linux.json), both readings turned “red badge” into “red bench”. Offline compute time includes decoding and depends on machine load. It does not measure how quickly the speakers went quiet.

## Playback, review and restart

The [Chromium](room-linux.json) and [Edge](room-windows.json) tests each passed three times with generated window content, real local OCR, synthesized speech and simulated devices. The tests interrupt playback with a question, check the answer against a visible word, correct a question locally and inject a draft to exercise review deterministically. Switching off speech, question handling or the microphone clears that draft. A late event cannot restore it. Restart requires a new microphone-ready event. Escape closes capture.

[Three early attempts](room-initial-linux.json) timed out during revocation. [Two of three retries](room-restart-linux.json) timed out restarting the microphone. Glide now waits for the old input thread before permitting a new stream. The final runs on both systems additionally checked that an old device error cannot switch off the indicator for a new input and that a current error stays visible.

Local Qwen with a keyword spotter and both question recognizers passed at 16 and 44.1 kHz on [Windows](gguf-windows.json) and [Linux](gguf-linux.json). Each run accepted one exact follow-up and answered from the test pixels. The simulated speaker was observed to stop at 180–183 ms with 50 ms polling. These device-free measurements cannot establish acoustic latency or human transcription accuracy.

## Time spent on the first audio block

The [worker test](../../voice/check_turn_cost.py) alternates six arm and six disarm operations. It feeds one silent block after each transition at 44.1 kHz. The new implementation prepares one unused open-vocabulary decoder ahead of time. The measured interval excludes preparation time, startup and speech decoding. A transition can still stall if preparation is incomplete.

| Test | Earlier median / maximum | Prepared median / maximum |
| --- | ---: | ---: |
| [Windows](cost-windows.json) | 151.5 / 205 ms | 3.5 / 9 ms |
| [Linux](cost-linux.json) | 65 / 79 ms | 2 / 3 ms |

Both final runs used a background thread that permits shutdown during preparation of the next decoder. This test does not establish what caused the queue gap in the physical check.

## Reproduce locally

Run from the runtime root. The first command uses only saved reports and the Python standard library. For the replays install the [speech dependencies](../../voice/SETUP.md), FFmpeg with Flite and the indicated models. Substitute local paths. Only use trusted source files with `--baseline`, which imports Python code.

```sh
python -B -S eval/audit_generalization.py
git show a19d9c7:voice/followup.py > /tmp/glide-baseline-followup.py
git show a19d9c7:voice/session.py > /tmp/glide-baseline-session.py
python -m voice.check_generalization --model VOSK --question-model WHISPER --baseline /tmp/glide-baseline-followup.py --output baseline.json
python -m voice.check_generalization --model VOSK --question-model WHISPER --output current.json
python -m voice.check_generalization --model VOSK --question-model WHISPER --cross-check --output strict.json
python -B -S eval/audit_generalization.py --strict-pair baseline.json current.json strict.json
python -m voice.check_turn_cost --model VOSK --baseline /tmp/glide-baseline-session.py
python -m duplex.check_room_conversation --model VOSK --tessdata TESSDATA --question-model WHISPER --cross-check --repeat 3
python -m duplex.check_conversation --model VOSK --tessdata TESSDATA --question-model WHISPER --cross-check --gguf QWEN --planner-python PYTHON --spotter-model SHERPA
```

Add `--edge` to the browser test on Windows. For an attended run, `python -m voice.conversation_check --model VOSK --question-model WHISPER --cross-check --score-questions` requests local opt-in. Version 3 records whether cross-checking was enabled. Each draft is scored separately. No recorded text or audio is stored. Only exact automatic matches with confirmed cutoff and no gaps pass.

## Paced audio and worker stalls

[The physical test](../transcription/README.md#attended-windows-cross-check) returned zero exact automatic questions. We followed it with a real-time replay through the same input callback. The replay uses the SLT voice on the three displayed questions and generated speaker output. It feeds 50 ms input blocks at wall-clock speed. The microphone signal does not include a reconstruction of the room or the participant’s voice. A PCM digest identifies the input to each trial. Each platform used its own earlier set of generated 16 kHz clips. For 44.1 kHz the harness resampled those clips before playback.

| Run | Max worker time per question in ms | Automatic exact | Exact drafts | Queue gaps |
| --- | --- | ---: | ---: | ---: |
| [Linux, 44.1 kHz](paced-linux.json) | 16, 19, 27 | 2 | 1 | 0 |
| [Windows, first 44.1 kHz run](paced-original-windows.json) | 453, 373, 338 | 2 | 1 | 0 |
| [Linux, 16 kHz](paced-16k-linux.json) | 31, 10, 9 | 2 | 1 | 0 |
| [Windows, 16 kHz](paced-16k-windows.json) | 483, 369, 431 | 2 | 1 | 0 |
| [Windows, latest 44.1 kHz run](paced-windows.json) | 417, 658, 246 | 2 | 1 | 0 |

A separate [Windows timing probe](native-timing-windows.json) wrapped native recognizer calls with a wall-clock timer. In the default run a single Vosk AcceptWaveform call on the input thread took 1,104 ms. One trial had a queue gap. A separate process with OPENBLAS_NUM_THREADS, OMP_NUM_THREADS and MKL_NUM_THREADS all set to one also recorded a queue gap, with zero exact automatic answers. CPU load and instrumentation affect these figures. We did not change the default thread or input rate settings. The attended check did not record individual call durations, so these data cannot identify the exact cause of its gaps.

After a gap the optional revision recognizer can be unready. The [regression test](../../voice/test_late_revision_decoder.py) holds that recognizer back, injects a gap and exercises Stop on the first valid frame. The Stop recognizer can now proceed while the optional decoder initializes. Revisions wait for 350 ms of fresh quiet when it becomes available. This fix cannot prevent stalls inside the primary recognizer itself.

To replay the synthetic inputs, use the fixture ZIP from the [transcription benchmark](../transcription/README.md#reproduce). Substitute 16000 to compare input rates. The standard library audit checks the saved timing and outcome fields, including negative results.

```sh
python -m voice.check_capture_load --model VOSK --question-model WHISPER --cross-check --fixtures questions.zip --rate 44100
python -B -S eval/audit_transcription.py
```
