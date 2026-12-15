# CPU Whisper replay experiment

This Linux experiment reuses the same Flite speakers, utterances, 16 kHz audio, catalog and text gates as the hands-free survey. Each WAV contains one complete utterance with its boundaries supplied to the model. It classifies drafts in memory and has no microphone, job controller or panel integration.

The tested public ggml Q5_1 models were obtained from the [whisper.cpp model repository](https://huggingface.co/ggerganov/whisper.cpp/tree/main).

| Model | Bytes | SHA-256 |
| --- | ---: | --- |
| tiny.en | 32,166,155 | c77c5766f1cef09b6b7d47f21b546cbddd4157886b3b5d6d4f709e91e66c7c2b |
| base.en | 59,721,011 | 4baf70dd0d7c4247ba2b81fafd9c01005ac77c2f9ef064e00dcf195d0e2fdd2f |

The existing voice test environment supplies NumPy, FFmpeg/Flite and the harness. The experiment additionally uses pywhispercpp 1.5.1 and platformdirs. Supply the full path to an existing local model. The shorter context of 384 encoder positions accommodates these short utterances. The recognizer uses greedy decoding with one candidate, a 26-token cap, no carryover between utterances and no temperature fallback.

```text
python -m voice.experiments.whisper_survey --model LOCAL_GGML_FILE --audio-ctx 384 --threads 2 --threshold 0.75 --detail /tmp/glide-whisper-detail.jsonl
python -m voice.experiments.rescore /tmp/glide-whisper-detail.jsonl --threshold 0.55
```

The confidence threshold applies to the segment's geometric mean token probability. It has different semantics from a Vosk word confidence. The optional vocabulary hint gives only the app's name and catalog nouns. Case and punctuation normalization precede the exact command gate. Experiment output includes per-speaker scores, inference time and peak process RSS. Several configurations ran concurrently on a four-vCPU devbox, so the latency measurements include CPU contention.

The existing streaming Vosk agreement gate scored 10/32 on the original intended commands and 6/9 on the held-out intended commands. It emitted no false activations on the 16 and 54 negative controls. The alternate Whisper models below use isolated, already-segmented audio, including the active revisions. A deployment would also need its own endpointing, gap invalidation, stale-result handling and Stop-latency tests.

| Decoder and segment threshold | Original exact / 32 | Holdout exact / 9 | False activations / 70 |
| --- | ---: | ---: | ---: |
| Vosk streaming baseline | 10 | 6 | 0 |
| Tiny .75 | 1 | 0 | 0 |
| Tiny .55 | 5 | 2 | 0 |
| Tiny, no confidence cutoff | 11 | 4 | 0 |
| Base .75 | 3 | 0 | 0 |
| Base .55 | 11 | 1 | 0 |
| Base, no confidence cutoff | 17 | 3 | 0 |
| Tiny with catalog names and timestamps, .55 | 5 | 0 | 0 |
| Tiny with catalog names and timestamps, no cutoff | 17 | 5 | 2 |

Each unhinted model decoded 111 clips using two threads. Tiny averaged 0.806 seconds per clip (p95 1.768 seconds, 126.2 MiB peak RSS). Base averaged 1.392 seconds (p95 2.663 seconds, 167.9 MiB). The hinted Tiny run used one thread and averaged 0.960 seconds (p95 1.412 seconds, 135.9 MiB). An exploratory run with the library's default temperature fallback took up to 7 seconds on early short clips and was stopped. The two model downloads totaled 91,887,166 bytes. Neither alternate decoder improved held-out accuracy over the existing streaming baseline.

The two hinted false activations were “archive Alice” → “archive Atlas” and “pin oral” → “pin Coral.” Both occurred with the confidence cutoff removed.

A further Tiny run with its full encoder context, native timestamp tokens, one CPU thread and a .55 cutoff matched 1/32 intended commands on the original survey, with 0/16 false activations. It averaged 2.539 seconds per clip (p95 3.632 seconds, peak RSS 148.6 MiB).
