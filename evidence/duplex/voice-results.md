# Interruption during playback

The Linux synthetic live-stream check recovered a quiet “Glide stop” over reflected playback. The earlier gate missed it. The updated gate stopped the synthetic job and cancelled the active simulated speaker output after receiving 2,300 ms of input, with zero capture gaps. This check uses the production microphone callback, queue, echo filter, recognizer and cancellation event. Simulated sample clocks determine the input timestamp. Only the decode duration uses a wall clock. [Live-stream results](voice-stream.json)

| Linux paired replay | Commands before → after | False Stops before → after |
| --- | --- | --- |
| Filtered playback challenge with keyword verifier | 5/7 → 6/7 | 1/10 → 1/10 |
| Noisy Cancel with keyword verifier | 7/12 → 7/12 | 0/48 → 0/48 |
| Noisy Cancel with Vosk alone | 6/12 → 7/12 | 0/48 → 0/48 |
| New echo paths, original synthetic voices, with verifier | 6/9 → 6/9 | 0/12 → 0/12 |
| New eSpeak NG voices, with verifier | 1/8 → 1/8 | 0/42 → 0/42 |

Each pair uses identical audio. Counts exclude end-of-file decisions. No previously rejected control activated in any of these suites. The existing false Stop follows a 625 ms pause in “Glide stop by the bank.” The new independent-voice suite still missed seven of eight attempts. Model confidence fluctuates slightly between decodes. These measurements do not establish human first-attempt reliability or physical speaker cutoff. [Playback challenge](voice-challenge.json) · [Cancel with verifier](voice-cancel.json) · [Cancel with Vosk alone](voice-cancel-base.json) · [Room variants](voice-rooms.json) · [Independent voices](voice-holdout.json)

A second Vosk pass runs only on an exact two-word Stop or Cancel when one word falls between 0.55 and 0.80 and the other scores at least 0.90. The existing keyword verifier gets first opportunity to confirm it. The second pass estimates the noise spectrum in the same utterance, attenuates it, restores signal level, and decodes the same catalog and competing phrases. Both resulting words must match and score at least 0.90. This uses the same acoustic model, so agreement does not establish independent speaker identity. It requires NumPy, uses at most four seconds of microphone PCM in memory and saves no user recordings, templates or transcripts. The normal job, input and capture-generation checks govern the resulting Stop. The default sensitive preference remains off.

## Windows reproduction

From the extracted runtime directory, after local speech setup, run PowerShell:

```powershell
$py = '.\.glide-venv\Scripts\python.exe'
$model = '.\vosk-model-small-en-us-0.15'
& $py -m voice.check_barge_stream --model $model
& $py -m voice.check_barge --model $model --suite challenge
& $py -m voice.attempts --model $model --phrase stop
```

For paired runs with the optional keyword model, append `--spotter-model .\sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01`. Choose `--suite cancel`, `--suite holdout`, or `--suite rooms` to reproduce other replay comparisons. The Windows holdout uses the local SAPI voice. The Linux holdout uses two eSpeak NG voices.

The final command opens a three-attempt attended check. Select **Enable microphone and speaker**, then **Start trial**. Say “Glide stop” once when the check sentence starts or the on-screen cue changes. Tab moves focus, Space activates the focused button, and Escape closes the check. The microphone remains enabled between trials. Results include match categories and timing. A new `noise_confirmed` field identifies a Stop recovered by the second pass. Close the check to revoke input. Run again with `--phrase cancel` to test the other command.
