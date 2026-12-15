# Offline verification for “Glide stop” and “Glide cancel”

The optional Sherpa-ONNX verifier listens to the same mono PCM as the primary recognizer. It supplies a second opinion when Vosk returns the complete two-word command with borderline word confidence. The verifier alone can hear the keyword inside a longer sentence. Only the command gate in `VoiceSession` can stop the active job.

Both words normally need confidence of at least 0.80. To confirm an uncertain command, the second recognizer must match the same phrase in the same segment. The lower word score must be at least 0.55 and the higher at least 0.90. A different command, a missing word, or a keyword hit on its own never qualifies. The separate sensitive option is described in [voice preferences](README.md).

## Setup

Use the [guided setup](SETUP.md) with `--install --keyword` or install the packages and weights manually.

In the voice environment, install `sherpa-onnx==2.0.4`. The voice requirements already include NumPy. Download and extract the English `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2` archive once. Pass the extracted directory containing `tokens.txt` and the ONNX files to the verifier. All recognition runs locally on one CPU inference thread. [Pretrained model documentation](https://k2-fsa.github.io/sherpa/onnx/kws/pretrained_models/index.html#sherpa-onnx-kws-zipformer-gigaspeech-3-3m-2024-01-01-english) · [Official model download](https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2)

The archive SHA-256 is `f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a`. The archive README declares “Apache License 2.0.” Sherpa-ONNX source carries Apache-2.0. The adapter verifies the three quantized ONNX files and the token vocabulary before native initialization. The weights occupy about 5.1 MiB. [Model card](https://www.modelscope.cn/models/pkufool/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01) · [Sherpa-ONNX license](https://github.com/k2-fsa/sherpa-onnx/blob/master/LICENSE)

Windows x64 CPython 3.14 has a published wheel. Binary-only dependency resolution succeeded for `sherpa-onnx==2.0.4`, `sherpa-onnx-core==2.0.4` and NumPy 2.5.5 for that platform. The full replay ran on Linux x64 CPython 3.12.3, and a clean command replay also passed on Linux x64 CPython 3.14.10. [Windows wheel and hashes](https://pypi.org/project/sherpa-onnx/2.0.4/#files)

## Stream lifecycle

Create the engine once, then create a stream with `StopSpotter(model_directory).stream(sample_rate)`. Feed successive 16-bit little-endian mono PCM byte blocks to `stream.accept(block)`. The stream keeps native features in memory. A temporary UTF-8 file holds the constant keyword tokens during model initialization. Microphone samples never enter that file.

`stream.matched` reports a hit within the current segment. When Vosk has completed the utterance, `stream.finish()` pads the end with silence to resolve trailing model context and returns the verdict. Reset with `stream.reset()` after each utterance, capture gap and job boundary. The independent model receives the capture sample rate and handles its own resampling. The check exercises 16, 44.1 and 48 kHz input.

## Reproduce the synthetic measurements

Run from the runtime root with the voice requirements and the optional wheel installed.

```text
python -m voice.check_spotter --model PATH_TO_EXTRACTED_MODEL
python -m voice.check_spotter --model PATH_TO_EXTRACTED_MODEL --flite
```

The second command adds four FFmpeg/libflite voices speaking 12 phrases each. Both checks run without audio devices. The historical Stop-only table below predates the addition of Cancel. See the [current results](../evidence/next/README.md) for both commands. The table counts keyword detections before the whole-utterance Vosk gate. The 17 challenge cases reuse some of the 19 fixture recordings. The four Flite voices also overlap with the fixture generators.

| Input | Keyword detected in commands | Keyword detected in controls |
| --- | ---: | ---: |
| Committed fixtures | 4/4 | 4/15 |
| Raw challenge | 1/7 | 5/10 |
| Echo-filtered challenge | 5/7 | 6/10 |
| Additional Flite cases | 3/4 | 10/44 |

The verifier missed the `kal` voice saying the command. All four voices saying “light stop,” “flight stop” and “slide stop” were rejected. False keyword hits included “glide stopped,” “glide shop,” “guide stop,” and the target embedded in longer speech. The raw challenge also produced a hit on speaker playback alone. The production echo filter removed that hit. The filtered figures above used `voice/echo.py` with SHA-256 `9194efe116bcba44ba47489ca27ce6b3c4857fa5ba5dcec5c30efa9619c013e1`.

With the original challenge echo filter, the spotter corroborated the filtered reflective-clear command using only the first 2.30 seconds of audio. The 320 ms chunk model emitted the streaming hit at 2.40 seconds, but endpoint padding supplied a verdict at the primary decision time. With the revised echo filter above, a combined-session run recovered moving-path-quiet-voice at 2.55 seconds with minimum Vosk confidence 0.61. A 625 ms pause within “Glide stop by the bank” produced a high-confidence false dispatch from the primary recognizer. These experiments used synthetic speech throughout.
