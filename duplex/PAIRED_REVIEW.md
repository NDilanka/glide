# Optional local speech review

If you often lose the beginning of a request or a correction, try this option on the practice journal before using it on another local page. It runs a third acoustic model alongside Vosk and Whisper. The extra model uses more memory and can increase review time or reject a valid request. The original two-model mode is the default. A typed correction and **Choose from list** remain available.

## Local setup

Use an environment with Python 3.11 or later, [the local speech dependencies](../voice/SETUP.md), NumPy, Playwright and `sherpa-onnx==2.0.4`. Obtain the four files below from the [pinned sherpa-onnx export](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tree/84b478d541cdbf0c296a7ab5f1e20a6f8f998114). Together they use about 661 MB of storage. Keep the filenames unchanged in one directory. The [loader](parakeet.py) checks all four SHA-256 values before loading the model. Glide neither bundles the weights nor fetches them in the background.

- `tokens.txt`
- `encoder.int8.onnx`
- `decoder.int8.onnx`
- `joiner.int8.onnx`

NVIDIA trained [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2). Its weights are licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The sherpa-onnx project exported and quantized the model. The MIT license on Glide's source does not cover these model files.

Run either command from the runtime root. On Windows add `--edge`.

```sh
python -B -m native.web_control.driver --voice-demo --speech-model "$VOSK" --question-model "$WHISPER" --review-parakeet "$PARAKEET"
python -B -m sim.downloads.driver --speech-model "$VOSK" --question-model "$WHISPER" --review-parakeet "$PARAKEET"
```

For the launcher, add `--voice-web` alongside these three model flags. The additional model is confined to **Local web app** and **Moving download queue**. Live conversation has a separate setting for [question drafts](../voice/SETUP.md). Audio starts only after local microphone opt-in.

## What changes

The two Vosk readings continue to drive provisional feedback. The local [paired verifier](paired_review.py) passes the same utterance to Whisper and Parakeet. Only Whisper gets the visible labels as pronunciation context. Parakeet reads the audio without those hints. In automatic mode a speculative reading over a pause is revoked if speech resumes. Only the complete turn can reach review. In manual mode press **Done speaking** before the time limit.

Each review still needs one eligible button or sample file. A conflicting or unresolved target in the additional reading blocks the proposal. An unclear opening followed by a clear correction can still resolve to the same target. To recover an otherwise unconfirmed choice, both full readings must agree on the normalized words of an explicit location request. The streaming readings must be consistent with the named targets, with the final label at the end of at least one. Negation, alternatives, unsupported actions or conflicting labels can block review.

The two models can make the same mistake. Check the highlighted label, destination and filename. **Run this step** or **Save** is a separate decision. Stop, Escape or editing the request invalidates pending results. An in-flight native inference call can continue briefly while its answer is discarded. No remote provider is selected on failure.

## Measurement

On the [three eSpeak voices](../evidence/review/voices-paired-linux.json), adding Parakeet improved correct final targets from 6 to 10 of 18 requests. Both configurations withheld all 24 controls. On the [six Flite boards](../evidence/review/paired-boards-linux.json), correct finals fell from 42 to 40 of 60. One target was recovered and three previously correct choices were withheld. Neither method emitted a wrong final on those boards. Keep the original mode for general use until independent voices show a consistent advantage.

An automatic journal trial repeatedly withheld a direct request for Toolbar even when the corrected request worked. The [manual journal](../evidence/review/paired-manual-linux.json) and [file queue](../evidence/review/paired-queue-linux.json) completed their separate generated checks. These are Linux CPU results. They do not measure live microphone accuracy on Windows.

The [speech evidence](../evidence/review/README.md) distinguishes tests that supply exact clip boundaries from streaming inputs. To reproduce the paced panel, install eSpeak NG with English voices. The command renders local synthetic audio and does not open the microphone. Run it once without the last option and once with it.

```sh
python -B -m duplex.check_voice_transfer --model "$VOSK" --question-model "$WHISPER" --review-parakeet "$PARAKEET"
python -B -m duplex.check_paired_boards --model "$VOSK" --question-model "$WHISPER" --tessdata "$TESSDATA" --parakeet-model "$PARAKEET"
python -B -m native.web_control.check_manual_voice --speech-model "$VOSK" --question-model "$WHISPER" --review-parakeet "$PARAKEET"
python -B -m sim.downloads.check_voice --speech-model "$VOSK" --question-model "$WHISPER" --review-parakeet "$PARAKEET"
```
