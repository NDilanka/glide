# Pause on similar speech

With this preference on, an armed job can stop when the catalog decoder finishes a short utterance that resembles “Glide stop” or “Glide cancel.” Use it if an unintended pause is preferable to continuing through a missed interruption. The microphone requires its usual separate consent. The preference starts off in each new session.

The eligible decodes are the thirteen existing two-word competitors in `STOP_NEAR_MATCHES`, including “light stop,” “glide stopped,” and “flight cancel.” Both word records must match the decoder text and each score at least 0.50. A natural decoder endpoint is required. Partial results and the final flush of a file do not qualify. A longer spoken sentence can still be misheard as two words. The preference adds no audio buffer, third-party inference, stored recording or transcript.

The event sets the already-armed stop flag and silences current Glide output. Further work requires the usual host controls. Its `near_match_halt` and `precautionary` flags distinguish this event from a recognized Stop or Cancel. The diagnostic category is `precautionary_near_match`. Hosts can pass `near_match_halt=True` to `VoiceSession` in catalog or hybrid mode or call `set_near_match_halt(enabled)`. Changing the setting invalidates queued audio from the earlier setting.

## Paired synthetic replay

Each suite sends identical microphone PCM through the normal 50 ms decoding path twice with echo filtering where the suite provides a speaker reference. Both configurations use Vosk small US English 0.15 and the optional Sherpa keyword verifier. The sensitive exact-match preference was off. Sensitivity counts an intended spoken command that interrupted the job before the end-of-file flush. Specificity counts a control that left work running. The table gives the exact numerator and denominator so that the small sample sizes are visible.

| Linux suite | Sensitivity, default | Sensitivity, opt-in | Specificity, default | Specificity, opt-in |
| --- | ---: | ---: | ---: | ---: |
| Playback challenge | 6/7 | 6/7 | 9/10 | 7/10 |
| New echo paths, same synthetic voices | 6/9 | 7/9 | 12/12 | 9/12 |
| Noisy Cancel | 7/12 | 8/12 | 48/48 | 26/48 |
| Two eSpeak holdout voices | 1/8 | 4/8 | 42/42 | 26/42 |

The opt-in recovered three additional attempts in the holdout and interrupted on sixteen additional controls. In the noisy Cancel suite, extra pauses included the intended near-sounding controls “light cancel” and “glide cancelled,” two versions of “glide cancel now” and a negated sentence. The original playback challenge still interrupted on a 625 ms pause within a longer sentence. Several suites reuse voices or source audio. Each suite has its own denominator.

The preceding physical Windows check registered one exact interruption in three attempts. Both misses produced a near-match diagnostic. That diagnostic omits recognized words, scores and whether a partial or endpoint delivered the result, so this data cannot establish that either missed attempt meets the new rule. An attended run with the preference enabled is needed to measure that.

## Reproduce

From the runtime root with the speech dependencies and models installed, run these PowerShell commands. The Linux holdout uses two eSpeak NG voices. Windows generates its local SAPI voice for the synthetic Cancel and holdout suites.

```powershell
$py = '.\.glide-venv\Scripts\python.exe'
$model = '.\vosk-model-small-en-us-0.15'
$keyword = '.\sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01'
foreach ($suite in 'challenge','rooms','cancel','holdout') {
    & $py -m voice.check_precaution --model $model --spotter-model $keyword --suite $suite
}
& $py -m unittest voice.test_precaution
```

The check prints the hash of the PCM, paired counts and the unit-tested halt category’s source cases. It runs without opening either audio device.
