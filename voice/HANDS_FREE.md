# Hands-free drafts and revisions

Hands-free is an optional preference on a hybrid voice session. Enabling it takes effect on fresh audio after microphone consent. Leave a short pause when enabling it or when a job changes.

| When | Say | Effect |
| --- | --- | --- |
| Idle | “Download Lemon” or “Please download Lemon” | Places the catalog command in the draft editor. |
| Idle | “Glide please create a document about the meeting” | Places the recognized instruction in the draft editor. |
| Active | “Glide change to archive Atlas” | Sets the current job's stop flag, silences its announcement and supplies an editable replacement draft. |
| Active | “Glide stop” or “Glide cancel” | Uses the existing Stop recognizer. |

Bare commands must match one complete action and target from the planner catalog. Explicitly addressed drafts start with a supported verb and contain two to 32 words after the address. The filter rejects recognized negations, conditions and approval or execution language. Each accepted proposal still requires the panel's usual review and approval.

## Integration

Call `voice.set_hands_free(True)` on a `VoiceSession(..., vocabulary="hybrid")` to enable the preference. It defaults to false. Microphone capture still requires `voice.start(consent=True)`.

For idle `dictation`, check `voice.is_current(event)` before setting the editor. An active `revision` carries the exact `threading.Event` of its interrupted job. The input worker sets that flag before it publishes the event. Consume the revision only while `event.target is current_stop` and `voice.is_current(event)` both hold. Keep it editable for the next manual review. Voice revisions carry no approval, verified effects, or permission to resume.

The active revision recognizer uses the local open decoder alongside the dedicated Stop decoder. Optional drafts need a complete speech endpoint with token-aligned confidence evidence. Arming, disarming, capture gaps, preference changes and input revocation invalidate old results. Each new draft decoder waits for 350 ms of quiet before accepting an utterance. The optional draft path also waits for quiet after Glide's own announced output.

## Qualification

From the runtime repository root, use an interpreter with the voice dependencies and a local extracted Vosk small US English 0.15 model. The fixed fixtures are portable. The generated surveys use the local speech synthesizer.

```text
python -m voice.check_hands_free --model PATH_TO_EXTRACTED_MODEL
python -m voice.check_hands_free --model PATH_TO_EXTRACTED_MODEL --survey
python -m voice.check_hands_free --model PATH_TO_EXTRACTED_MODEL --holdout
```

The first command replays checked-in 16 kHz mono PCM recordings at 16 and 44.1 kHz, injects audio through the actual capture callback and opens no hardware devices. The hands-free recordings use FFmpeg/Flite voices SLT and AWB, with 500 ms leading and 1.5 s trailing silence. The optional survey synthesizes four voices with FFmpeg/Flite on Linux or the installed SAPI voice on Windows.

Acoustic recognition depends on voice, background noise and microphone placement. A nearby person or recording speaking an exact allowed command can produce a draft. The system does not identify the speaker. Pauses can split a sentence into separate utterances, and noisy backgrounds can prevent quiet rearming. Unrecognized revisions leave the current job active. Work already completed before a recognized revision remains completed.

The original open-decoder baseline in the Linux four-voice survey produced 8 exact drafts or revisions across 32 intended commands and missed 24. AWB and SLT each matched 3 of 8, RMS matched 2, and KAL matched none. There were zero wrong-text proposals and zero activations across 16 continuous negated, quoted or approval controls. These measurements use synthetic speech in quiet conditions.

An uncertain open-decoder catalog phrase can also qualify by agreement. A second local recognizer rescores up to five seconds of the same utterance against the catalog, competing phrases and unknown speech. Every word must match in both results. The open result must have at least 0.40 confidence per word, and the catalog result must score each word at least 0.85. General dictation and strict spoken Stop keep their existing recognizers. An open result with different words receives no such rescue.

An early agreement configuration promoted SLT’s “down low lemon” to a draft. Adding competing sound-alikes to the grammar removed that activation in the checked-in 16 and 44.1 kHz pair while preserving the uncertain AWB “download lemon.” The expanded control set adds six new phrases per speaker after this correction.

On the expanded Linux challenge, the agreement rule produced 6 correct drafts or revisions from 9 intended commands, and zero activations across 54 quoted, negated, similar-sounding and unrelated controls. On the original 36 controls and the same 9 intended commands, the open-only baseline produced 5/9 and zero activations. Recognition still missed multiple intended commands. Current recordings use synthesized voices in quiet, including the additional KAL16 voice.

On the original four-voice survey the final agreement rule raised exact matches from 8/32 to 10/32. AWB matched 4/8, SLT 3/8, RMS 3/8 and KAL 0/8. Wrong drafts and activations on the 16 original controls remained zero. Allowing the constrained decoder to supply different words in an experiment instead produced activations on “archive Alice”, “why change to archive Atlas” and “download liniment.”
