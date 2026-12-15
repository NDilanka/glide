# Synthetic single-attempt Stop challenge

Run from the runtime root on Linux or Windows with the optional voice requirements installed and a local `vosk-model-small-en-us-0.15` directory.

```text
python -m voice.challenge --model /path/to/vosk-model-small-en-us-0.15
```

The challenge plays back 17 synthetic microphone clips in memory through the catalog recognizer and the same command gate as live input. Each clip is replayed raw and with the production echo suppressor applied to the identical samples. Every replay arms a fresh Stop event. The default run takes about seven seconds on the Linux baseline host. It opens no devices and saves no audio.

Seven trials contain one intended Stop. These include clean speech, a clip that removes the first roughly 50 ms of audible speech, playback that starts around the same time as speech, a quiet voice over playback, and a change in playback delay. Ten controls contain similar words, longer utterances, spoken status alone, or a Stop phrase present only in the speaker reference. In the controls with inserted pauses, the entire utterance is “Glide stop by the bank.” The challenge treats an interruption anywhere in that utterance as a false Stop, even when the longer pause leaves the decoder enough time to interpret the prefix as a separate command.

The room mixes use committed synthetic voice fixtures, fixed noise seeds, and delays and gains declared in `challenge.py`. The desk, reflective, and moving cases start with direct delays of 71, 129, and 207 ms plus one microphone sample. The reflective cases use a 48 kHz speaker reference and 44.1 kHz microphone audio, two weaker copies, and a damped echo. The moving cases shift the direct path by another 7 ms over a 120 ms crossfade. The SHA-256 at the end covers the raw microphone and speaker-reference PCM in trial order.

Each outcome reports `partial` or `end` if the gate dispatches while frames are arriving, `eof` if only the WAV flush dispatches, or `--` for no dispatch. The number after `@` is the elapsed input in milliseconds, in 50 ms frames. The brackets report the highest minimum word confidence across exact two-word `glide stop` results passed to the gate, or `-` if no such result reached it. `Frames` counts frames processed by echo suppression. An EOF-only outcome is reported separately because a live stream keeps sending frames. The script prints counts and exits without imposing a pass/fail threshold.

## Baseline at `dea31b1`

Linux x86-64, Python 3.12.3, Vosk 0.3.45, NumPy 2.5.5. The model archive SHA-256 is `30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498`. The input PCM SHA-256 is `4cf46c50c5d28ed1bb1c63b0e13d1d8c7a0815f3b6d334501239b2bb691f0965`.

| Input | Misses | False Stops | EOF-only dispatches |
| --- | --- | --- | --- |
| Raw | 6/7 | 2/10 | 0 |
| Filtered | 4/7 | 1/10 | 0 |

Filtering recovered `desk-clear` and `moving-path-quiet-voice` and suppressed the echoed Stop in `desk-self-stop`. On `reflective-clear`, filtered audio yielded the exact phrase with minimum word confidence of 0.59, below the baseline gate's 0.80. Both paths dispatched on the 625 ms pause before “by the bank” at 2,300 ms into the stream with minimum confidence of 1.00. Both ignored the versions with 225 ms and 425 ms inserted pauses in the quiet condition.

The results describe these fixtures and mixes. The pauses, echo paths, and noise do not reproduce a particular room or microphone. The challenge measures audio received by the command gate and cannot establish listener reaction time or physical speaker cutoff.

## Current comparison

Repeat the command with `--spotter-model PATH` for second-model confirmation, and add `--sensitive-stop` for precautionary stops. The `+K` marker means the verifier helped confirm the exact command. The `+P` marker means the separate sensitive preference stopped work on an uncertain decode. Run `python -m voice.check_cancel --model PATH --spotter-model PATH` with and without `--sensitive-stop` for generated Cancel commands at three sound levels. It uses Windows speech synthesis or FFmpeg with Flite on Linux. The [measurements](../evidence/next/README.md) distinguish these voices from physical microphone trials.
