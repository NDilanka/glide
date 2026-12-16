# Spoken button review on Windows and Linux

These are development measurements. The original voice steering panel remains read-only. The [local app adapter](../../native/web_control/README.md#choose-a-button-by-voice) uses rendered button labels and requires a separate approval to click. No matched Skydive run was available.

## Browser exercises

Both Windows Edge 159 and Linux Chromium 160 ran the local browser path with generated audio through a Web Audio source, the capture worklet, Vosk and Whisper. Playwright performed the separate approval in these synthetic tests.

- **Practice journal** · A direct request proposed Toolbar, then a simulated layout change invalidated it. On a separate correction an initial Menu preview changed to Toolbar. The review had the correct outline. Zero app clicks occurred before approval. Keyboard approval delivered one click and revealed the formatting controls. The tests also covered permission refusal, microphone loss, Escape, a changed and restored page, and movement between proposal and approval. [Edge](journal-windows.json) and [Chromium](journal-linux.json)
- **Vale simulator** · The fixture opened Notes and selected Coral with two setup clicks. The duplicate desktop and dock labels for Notes were ineligible. A generated request for Pin produced a single proposal. The simulator's own receipt stayed unchanged until Run, then recorded one more click, only Coral pinned, unchanged file state and zero downloads. [Edge](vale-windows.json) and [Chromium](vale-linux.json)

## Physical Windows checks

The user stopped the [first check](attended-first-windows.json) before any listening state was logged. In the [second check](attended-second-windows.json) the user allowed microphone access, but the window closed before Glide received samples. Neither produced a scored spoken request. The original flags cannot establish exactly which event interrupted setup.

An Edge permission prompt can take focus. A simulated blur during the prompt reproduced cancellation. The new version allows a pending permission decision to finish without processing any audio until focus is back. If focus is still absent when the device opens, Glide closes the track and offers local opt-in again. The green prompt depends on receiving audio. Losing focus during listening or approval still cancels. The browser tests simulate the prompt transition, permission denial and active capture loss.

The [third check](attended-third-windows.json) reached the listening state. The user reported speaking the correction once and seeing no confirmed button. There was no review, approval or click. The outcome counts as a missed request. The available flags cannot identify which decoder or agreement rule rejected it.

The [direct Windows check](attended-direct-windows.json) prompted “Show the toolbar”. Glide detected speech, displayed a provisional target, proposed the correct button and waited for user approval. The journal opened Toolbar and revealed its Bold control. The report recorded no gap or stream error. Listening to review took 5,815 ms including user response and speech time. These flags measure target selection and application effects. They cannot establish word-for-word accuracy.

Of the two checks that reached listening, the direct request succeeded and the correction missed. Two additional setup checks ended before listening. This small sample does not establish general reliability. No microphone data or recognized words were retained.

## Speech replay

Each host ran 88 generated clips with the English Vosk small model and base.en Q5_1 Whisper. These score identification of a visible target after one complete turn. The separate browser exercises above check actual effects. The original baseline is `f104d1b`.

| Set | Positive requests before → after, per host | Controls with no final or suggestion, per host | Exact transcription after, Windows / Linux |
| --- | --- | --- | --- |
| Original | 20/24 → 20/24 | 16/16 | 35/40 and 35/40 |
| Development | 6/12 → 10/12 | 12/12 | 19/24 and 20/24 |
| Independent | 6/12 → 7/12 | 12/12 | 19/24 and 19/24 |

The first 24-clip corpus was frozen before baseline measurements. After diagnosis we used it for development. Changes cover indirect requests, spoken corrections, and endpoint detection over stationary noise. A separate author froze the independent corpus with new labels and wording before testing the revised code. The gain there was one additional correct selection. The exact transcription totals did not improve on either 24-clip corpus. Neither host produced a wrong final or suggestion across the three sets. Linux split one independent request into multiple turns in both builds.

Preview errors remain visible. On the development set six controls per host produced a wrong preview. On the independent set seven controls per host and two Windows positives or one Linux positive produced a wrong preview. Windows had one more affected positive than the baseline. Previews have no approval authority. The original 40-clip receipts do not measure previews.

Inputs are paired within each host. Generated audio hashes differ between hosts. Model and screen hashes match. Timing in the 24-clip reports measures unpaced computation, so it cannot predict conversational delays. Each case has an outcome, acoustic condition and duration. No report contains microphone audio or recognized words.

## Reproduce

Use the [speech environment](../../voice/SETUP.md), Playwright, FFmpeg with Flite, local OCR dependencies and the pinned model files. Run from the runtime directory. On Windows add `--edge` to the two browser checks.

```sh
python -m native.web_control.driver --verify-voice --headless --speech-model "$VOSK" --question-model "$WHISPER"
python -m sim.check_voice_review --speech-model "$VOSK" --question-model "$WHISPER"
for suite in check_confirmed_steering check_steer_holdout check_steer_unseen; do
  python -m "duplex.$suite" --model "$VOSK" --question-model "$WHISPER" --tessdata "$TESSDATA"
done
python -B -S eval/audit_voice_action.py
```

To reproduce the baseline in a separate archive of the original commit, copy only the two new benchmark modules into its duplex directory and run the same commands for the two 24-clip sets. The standard-library audit checks outcome consistency, counts and paired input identities in the saved reports. It does not rerun the models.
