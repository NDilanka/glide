# A distinct spoken Stop phrase

Select “red panda” to try an interruption with a different sound from “Glide stop.” Say the two words once, then pause. The user-paced check counts a success only when the expected codeword stops an armed job during active speaker playback. The earlier physical Windows run used “Glide cancel” and succeeded once in three attempts. It recorded near-match categories for both misses. It retained no speech to reprocess. [Prior physical trials](../evidence/duplex/voice-attended-windows.json)

From the runtime root on Windows:

```powershell
& .\.glide-venv\Scripts\python.exe -m voice.attempts --model .\vosk-model-small-en-us-0.15 --spotter-model .\sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01 --phrase red-panda
```

Select **Enable microphone and speaker**, then **Start trial** for each of three trials. The check closes the microphone after the last trial or a timeout. The JSON records distinguish a codeword candidate, an accepted codeword, an interruption by another command and an event outside playback. A codeword receipt with `corroborated` used the Sherpa keyword model. A receipt with `codeword_open_confirmed` used an unrestricted Vosk vocabulary. The check retains only the trial configuration, signal statistics, timings and decision categories.

Hosts enable the phrase for a session with `VoiceSession(model, vocabulary="hybrid", spotter_model=keyword_model, codeword_stop=True)`. Catalog mode is also supported. Existing sessions keep their previous grammar by default. The opt-in adds competing decodes for similar words, plurals, quotations and longer phrases. Only a natural endpoint from the catalog decoder qualifies. Both word records must spell the codeword. The second pass must agree through one of these paths.

- Sherpa hears the full codeword. Both catalog word scores must reach 0.80, or one must reach 0.90 and the other 0.55.
- Both catalog word scores reach 0.80 and an unrestricted Vosk decode of the bounded, level-normalized segment returns only the two codeword tokens, each at 0.90 or above. This uses the same acoustic model with a different language model. It runs only on qualifying candidates that Sherpa did not confirm.

The segment uses the existing in-memory rescoring buffer with a four-second cap. Recognition boundaries discard the buffer. No file, microphone recording or transcript is created by the detection path. The event sets the existing job's stop flag and silences Glide. Speech can miss or falsely stop a job, especially if someone says the codeword as a standalone utterance within a conversation. Keep the manual Stop control available.

## Linux CPU replay

Each condition used the first four seconds of the rendered attended-check announcement at −14 dB gain, simulated reflections and seeded noise. The harness applied the production echo filter and sent identical 50 ms PCM blocks to default and opt-in sessions. Within each voice, level and room, it also compared two different spoken commands, using default “Glide stop” as the reference phrase. Counts use stops before the end-of-file flush. Times in the fixtures measure input audio position and omit human reaction, physical device delays and decoder compute time.

| Synthetic voice and room | Default “Glide stop” | Enabled “Glide stop” | Enabled “red panda” | Default / enabled false stops |
| --- | ---: | ---: | ---: | ---: |
| Flite SLT and AWB, −26/−32 dBFS | 1/4 | 1/4 | 2/4 | 0/28 · 0/28 |
| Flite Kal and RMS, −29/−34 dBFS | 0/4 | 0/4 | 3/4 | 0/28 · 0/28 |
| eSpeak RP and US female variant, −30/−33 dBFS | 0/4 | 0/4 | 0/4 | 0/28 · 0/28 |

The four Flite voices informed development. In those mixtures Sherpa confirmed four codewords and unrestricted Vosk confirmed one. Both phrases missed all four attempts on the eSpeak voices tested after fixing the rules. All successful codewords reached an endpoint at 2.35 seconds into the clip. The 84 control clips include near-sounding speech, longer statements, speaker-only output and simulated speaker playback of the codeword. Some controls repeat the same synthetic voice across conditions. These trials do not establish physical microphone reliability. [Flite room one](experiments/codeword-original.json) · [Flite room two](experiments/codeword-holdout.json) · [eSpeak stress cases](experiments/codeword-stress.json)

To replay, run `python -m voice.check_codeword --model PATH --spotter-model PATH --suite original` and repeat with `holdout` and `stress`. Linux requires FFmpeg with Flite and eSpeak NG. Windows uses local SAPI speech for all three suites. Replay opens neither audio device.
