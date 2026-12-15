# Capture gaps during an interruption

In two attended Windows “red panda” trials at 44.1 kHz, neither interrupted playback. The first recorded eight gaps during other CPU activity. The second recorded an unconfirmed codeword and zero gaps. Earlier trial records combine all discontinuities, so the eight gaps cannot be attributed to a particular device or queue condition.

New attended records contain the following per-trial measurements. They retain no recorded sound or recognized text.

| Field | Meaning |
| --- | --- |
| `input_rate_hz` | Rate of the input stream observed in the trial. Zero indicates no measured block or reported gap. |
| `device_overflow_gaps` | PortAudio flagged input overflow in the callback. |
| `device_status_gaps` | The callback reported another device status without the input-overflow flag. |
| `queue_full_gaps` | The software queue reached its active limit when the callback tried to enqueue a block. |
| `max_queue_wait_ms` | Longest interval from callback arrival to starting work on a processed block. |
| `max_worker_ms` | Longest measured block on the worker, including any boundary reset, echo filtering and recognition. A block still in progress at the time the trial is read has not contributed its final duration. |

The scored conversation check from version 4 onward also records four stage maxima. The stages are turn setup (`max_generation_setup_ms`), echo filtering (`max_echo_ms`), command recognition (`max_commands_ms`) and the conversation handoff (`max_conversation_ms`). They are wall-clock intervals and include scheduling delays. Work performed independently by the question decoder may overlap these measurements. Maxima can come from different blocks and should never be added together.

Version 6 of the direct check records the local model family and classifies a mismatch with the displayed script. The values `leading`, `trailing` and `both` mean at least two recognized words matched exactly one continuous part of the script and omitted one or both ends. Other mismatches receive `other`. A full match receives `exact`. Missing recognition stays unscored. These labels cannot establish whether the microphone clipped a word.

The three gap counters sum to `gaps`. Each discontinuity invalidates pending recognition. The callback clears expired blocks immediately. The normal queue holds 16 blocks of 50 ms (800 ms). During an active read-only interruption in [direct question mode](SETUP.md#optional-question-verifier), it can hold 28 blocks (1.4 s). This extra room is available only while a question is pending for the current turn. A newly armed turn starts with an empty queue and the ordinary limit. The question decoder has a separate queue of 40 blocks. Once it identifies the end of a direct question, it stops buffering additional sound for that clip. This prevents later silence from overflowing the queue while the model is still transcribing. The command listener continues to receive audio, and a cancellation still discards pending results.

The question waits for queued command audio to be processed. A recognized Stop takes priority. A stalled command listener can still delay Stop, so keep the on-screen controls available. Longer stalls, a full buffer or device faults can still cause gaps.

The [capture tests](test_capture_burst.py) inject a 1.1 s stall in command processing. The standard queue overflowed once. Direct mode delivered all 24 blocks in order. A separate test placed the recorded Stop fixture in the backlog while a simulated answer was ready. Stop won on both Windows and Linux. These tests exercise scheduling with synthetic devices. They cannot measure how reliably the microphone will hear a human speaker.

## Paced Linux replay

A synthetic device supplied 50 ms blocks on the wall clock to the production callback. It generated a reflected speaker reference, seeded noise and a Flite AWB command or near-sounding control, with local Vosk and Sherpa. The 16 kHz and 44.1 kHz inputs have the same source speech, timings and gains. Each native-rate mix generates its own sampled noise. Durations below describe one run with one BLAS thread.

| Input | Worker stall | Gap policy | Decoded frames | Software gaps | Longest worker / queue wait | Result |
| --- | ---: | --- | ---: | ---: | ---: | --- |
| 44.1 kHz codeword | 1.2 s | Retain invalid entries | 135 | 4 | 1202 / 1 ms | Interrupted |
| 44.1 kHz codeword | 1.2 s | Free invalid entries | 141 | 1 | 1203 / 255 ms | Interrupted |
| 44.1 kHz codeword | none | Free invalid entries | 160 | 0 | 46 / 20 ms | Missed |
| 44.1 kHz “red panel” | none | Free invalid entries | 160 | 0 | 26 / 1 ms | No stop |
| 16 kHz codeword | none | Free invalid entries | 160 | 0 | 27 / 2 ms | Interrupted |
| 16 kHz “red panel” | none | Free invalid entries | 160 | 0 | 26 / 0 ms | No stop |

The synthetic stall begins before the user phrase. The old policy discarded the entire earlier queue, so its wait statistic excludes those expired blocks. In the forced-stall trials the decoder processed a different segment of pre-command audio than in the uninterrupted trial. These outcomes establish recovery from software queue saturation in this scenario. Both accuracy and latency on the Windows device remain unverified.

From the runtime root, reproduce with `python -m voice.check_capture --model PATH --spotter-model PATH --rate 44100`. Add `--stall-ms 1200` to inject the stall, `--retain-invalid-queue` to reproduce the prior queue policy, or `--control` for the near-sounding control. Use `--rate 16000` for the second capture rate. This simulator opens neither a microphone nor a speaker.

A separate comparison held the microphone content fixed. Twelve echo-filtered 16 kHz clips from the original codeword suite were decoded at both rates, upsampling the same waveforms for 44.1 kHz. Both rates interrupted on 2/4 codewords and 0/8 “red panel” and “red pandas” controls. The two AWB hits reached 2.35 seconds at both rates. The decoder-rate comparison gives no evidence of an inherent accuracy advantage for 16 kHz. Run `python -m voice.check_capture_rates --model PATH --spotter-model PATH` to reproduce it.

## Attended rate comparison

Add `--prefer-16khz` to the normal `python -m voice.attempts --model PATH --spotter-model PATH --phrase red-panda` command for the 16 kHz condition. The microphone remains off until the participant chooses **Enable microphone and speaker**. With this option the session probes whether the device supports mono signed 16-bit input at 16 kHz and uses its native rate if PortAudio rejects that probe. Check `input_rate_hz` in each receipt. Without the option the session uses the native input rate.
