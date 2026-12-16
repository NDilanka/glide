# Voice steering

Try following a correction while someone is still speaking. The pointer, highlight, circle and note live in Glide’s viewer. The viewer cannot click, type into another app or approve an action. The [seven-panel launcher](../LAUNCHER.md) opens the offline version. The existing [Live conversation](SESSION.md) still handles spoken replies, local Whisper questions and interruption during playback.

## Try it offline

Use the runtime environment with [voice dependencies and English Vosk weights](../voice/SETUP.md), NumPy, Playwright, Pillow with scalable default fonts, tesserocr and English Tesseract data. Use an installed Playwright Chromium or pass `--edge` for Microsoft Edge on Windows. No account is needed.

```sh
python -B -m duplex.steer --model PATH_TO_VOSK_DIRECTORY --tessdata PATH_TO_TESSDATA
```

1. Begin on the built-in practice desktop. Try typing **Show the menu**, **Circle that**, **Add a note that says Check this later**, then **Clear**. Submitting a typed instruction ends microphone input and replaces the active request. Typing works locally in every provider mode.
2. Select **Enable microphone** and grant access in the browser. Wait for **Listening**. Say **Show the menu actually the toolbar** as one thought. Watch the dashed suggestion change. A solid outline marks the final result. A tentative match can be wrong.
3. Try Slow, Balanced and Fast. Pointer motion honors reduced motion. While the virtual cursor is visible, move inside the preview or press a key outside the controls. Glide hides the pointer, ends microphone input and stays paused until **Resume pointer**. Resuming leaves the microphone off.
4. In offline mode, choose **Share a window** and select one window or tab with readable English labels. Monitor and audio capture are refused. After a final match, **Follow label** switches off voice and watches for that exact label in fresh frames. A missing or repeated label ends tracking. The same words can describe a different control in a changed app. Check the result visually.
5. **Stop** or **Escape** ends sharing and microphone input, clears the view and revokes pending output. Closing the window ends the session. The normal microphone session has a five-minute cutoff. The practice check uses shorter trials.

The local speech grammar recognizes limited requests such as “find”, “where is”, “show” and corrections like “actually” or “I mean”. It is tuned for short, visible English text. Speech and typed requests use different parsers. A nearby speaker, an unrecognized word, a pause or poor OCR can change the result. Use the manual Stop control when needed.

## How a correction reaches the screen

The isolated browser page runs from an intercepted HTTPS origin in an offline context. No local web server is required. A Web Audio worklet emits numbered 50 ms blocks of 24 kHz mono PCM16. The [controller](steering.py) checks the view revision and sequence before delivering packets. The UI discards incoming microphone blocks during initialization and view changes. A discontinuity, a full queue or provider failure ends the turn. The interface has no action methods.

The [offline stream](local_stream.py) biases incremental Vosk recognition with visible words and tracks an unrestricted decoding in parallel. A confident conflicting interpretation can veto the final selection. Repeated OCR labels stay in the vocabulary so the decoder can recognize and decline them. A new instruction, changed view or takeover invalidates the previous suggestion. Each [provider](stream_types.py) receives an independent session for a newly enabled view. Stop clears local state immediately. An in-flight inference call may take longer to unwind.

The shared-window preview samples at a requested 200 ms interval. A changed frame hides stale results. Voice recognition starts afresh after 450 ms of stability, so animations may prevent it from starting and speech during a transition can be lost. Explicit tracking waits 240 ms before checking the new position with OCR. Neither path sends a live window to an external model. The [measurements](../evidence/steering/README.md) separate correction, exact words, motion and application effects.

## Check a spoken match with two models

For local speech, add `--question-model PATH_TO_WHISPER_BIN` to the steering command. Use the pinned base.en or small.en weights and pywhispercpp from [the follow-up setup](../voice/SETUP.md). The launcher exposes this mode through `--verify-steering --question-model PATH_TO_WHISPER_BIN`. The default remains Vosk-only for installations without Whisper. In the first physical Vosk-only test two of three final labels were wrong. Keep final pointing under visual review.

[CheckedStream](checked_stream.py) keeps up to 1.2 seconds before onset in memory. It waits for a sustained fall in level relative to the speaker and a stable partial interpretation. A detected segment boundary alone cannot finish a turn with ongoing loud speech. An incomplete correction gets extra time. When a stable background precedes a clear speech onset, the detector also considers a sustained return to that background level. The second model decodes the completed utterance with a vocabulary hint made solely of visible OCR words. Only one verification job may run. New speech revokes its pending answer. A turn that ends while the model is busy may go unanswered.

The [agreement check](steer_consensus.py) requires both models to parse a pointing request and agree on a unique visible label. Identical normalized requests can pass directly. A clipped scene reading can be corroborated when both unrestricted readings identify the same request and the verifier accepts that target. The two Vosk readings share an acoustic model. Indirect location questions and spoken corrections are covered in the [replay results](../evidence/voice-action/README.md). Negation, conflicting labels and unsupported actions can veto the result. If the last word matches but the second model cannot establish a pointing request, the viewer may ask the user to confirm by typing. Suggestions do not move the pointer or supply a target for “that”.

When local verification is enabled, early highlights require supporting evidence from the unrestricted Vosk reading. This can suppress both distracting and useful previews. Final verification still runs on requests that had no preview. The [one-shot button review](../native/web_control/README.md#choose-a-button-by-voice) separately waits across hesitations before offering approval. The continuous pointing panel checks for renewed speech and fading syllables before treating a pause as complete. See [transcription and noisy pauses](../evidence/phrases/README.md) and [measured tradeoffs](../evidence/turns/README.md).

## Experimental direct audio and image providers

Select the provider when launching the panel. Both options require a separate checkbox before enabling the microphone and accept only the generated practice screen. Stop cannot recall media already transmitted. A failed provider cannot silently switch to another one.

- **OpenAI Realtime** uses `python -B -m duplex.steer --provider openai --tessdata PATH`. Install `websockets==17.4` and set `GLIDE_OPENAI_API_KEY` privately. The Python process sends the practice image, its OCR labels and microphone audio to OpenAI. Provider terms and charges apply. The [adapter](openai_stream.py) requests [GPT-Realtime-2.1](https://developers.openai.com/api/docs/models/gpt-realtime-2.1) with [semantic turn detection](https://developers.openai.com/api/docs/guides/realtime-vad) and text output. It cancels a pending answer on new speech. Response previews appear after the provider commits a turn. The [transcript](https://developers.openai.com/api/docs/models/gpt-transcribe) is separate from model interpretation.
- **MiniCPM-o** uses `python -B -m duplex.steer --provider minicpm --tessdata PATH`. Run a trusted [MiniCPM-o Gateway](https://github.com/OpenBMB/MiniCPM-o-Demo/blob/47709a9210dfd71afa76c058e017fc8c4db5c8d2/docs-app/content/docs/en/realtime-api/video.md) with a certificate valid for `127.0.0.1`. The [adapter](minicpm_stream.py) targets `wss://127.0.0.1:8006/v1/realtime?mode=video`. Verify all downstream workers run locally and set `recording.enabled` to false before opting in. Check [upstream recording defaults](https://github.com/OpenBMB/MiniCPM-o-Demo/blob/47709a9210dfd71afa76c058e017fc8c4db5c8d2/config.py#L148-L163). Each input unit pairs one second of resampled 16 kHz audio with the practice JPEG. Model output returning to listening is distinct from measured microphone onset.

Only scripted loopback servers have verified these two protocols. The local Vosk path supplies the empirical speech results. Qualification still requires actual model responses, cost and device measurements, diverse speakers, longer sessions and separate playback tests. See the [comparison criteria](../PARITY.md).
