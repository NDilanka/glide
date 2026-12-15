# Two-clap Stop

With local microphone input enabled, hosts can call `VoiceSession.set_clap_stop(True)` to let two clap-like impacts interrupt the current job. The preference defaults to off. Clap twice roughly a third of a second apart, then pause. The listener emits the existing `VoiceEvent(kind="stop")` with `clap_stop=True` and the armed job's stop event. Idle claps produce no event. The cue has no approval or replay action.

The detector processes 10 ms PCM windows locally. It estimates a quiet baseline, checks for an abrupt, short broadband impact, and looks for another of comparable strength 180–550 ms later. It requires about 110 ms of quiet after the second impact. A missing capture block, a reported gap, disabling the preference, or switching jobs discards any partial pair. Glide’s own speaker output and the following 350 ms suppress clap recognition, including delayed microphone blocks that arrive after playback ends. Spoken Stop stays available during Glide playback.

## Reproduce the checks

```sh
python -m voice.check_claps --model /path/to/vosk-model-small-en-us-0.15
```

The check generates impacts at several amplitudes and spacings, exercises Vosk replay and the microphone callback with synthetic input, and tests stored speech and status fixtures. It opens no microphone or speaker. Each sample rate exercises the same scenario families.

| Linux per sample rate | 16 kHz | 44.1 kHz |
| --- | ---: | ---: |
| Accepted gain and spacing trials | 9 / 9 | 9 / 9 |
| Accepted harder positive trials | 4 / 7 | 4 / 7 |
| False Stops on speech, recordings mixed with status, tones, knocks, ticks, hiss and timing controls | 0 / 37 | 0 / 37 |
| False Stops on a separate pair of clap-like broadband impacts | 1 / 1 | 1 / 1 |

The harder trials passed for a moderately longer decay, moderate background noise, a second impact at 45% amplitude, and louder steady background noise. They missed a quiet pair over noise, a long reverberant decay, and a second impact at 16% amplitude. The separate false positive used the same noise-burst model with a different seed to represent unrelated, acoustically similar impacts. These results cover synthetic audio. Physical claps, microphones, playback paths, and real-world false Stop rates remain unmeasured.

Windows passed 9/9 standard and 3/7 harder trials at both rates. The extra miss was louder steady background noise. It also recorded 0/37 regular false Stops and triggered on the separate confusable pair.
