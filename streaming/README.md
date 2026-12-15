# Streamed Notes fixture

The authorized intent is to pin the Quartz note in a fresh offline copy of the simulated desktop. The local source yields bounded JSONL records for Notes, Quartz, Pin and the end marker. It produces each subsequent record after the current action has returned and the application receipt has been checked. The saved source and verification timestamps show whether a click completed before the next command or the end marker appeared.

The gate accepts an exact session, sequence number, operation and label. Its independent rule inspects the simulator's read-only click history, focus and Quartz pin state. When those preconditions hold, the Rust controller locates the next label from screenshots, recaptures it and uses Playwright mouse input. The optional local GGUF classifier can veto the rule. It sees expected and observed history and focus and emits one of two grammar-constrained words. Each model invocation starts an isolated process and loads the pinned model, so its measured decision cost includes startup. The verifier uses the simulator's application state for ground truth. The pixel controller receives only the approved label.

Run from the runtime root with the existing Playwright, Rust controller binary and English OCR setup.

```sh
python -B -m unittest streaming.test_gate
python -B -m streaming.check --verify --tessdata /usr/share/tesseract-ocr/5/tessdata --out evidence/duplex/stream-linux.json
python -B -m streaming.check --replay evidence/duplex/stream-linux.json
```

On Windows, add `--edge` and set `--tessdata` to the local directory containing eng.traineddata. To exercise the local classifier on the successful and unexpected-focus cases, add `--gguf PATH --llm-python PYTHON`.

Each host exercises seven fresh contexts. The negative cases cancel during controller recapture, change the session ID, duplicate a JSON field, substitute an unapproved label, repeat a sequence number, or start in an unexpected application. Replay checks full final state, ordered application clicks, OCR confidence and coordinates, cancellation evidence, gate decisions, and timing order. The command source and focus-change stimulus are scripted. Browser actions run against a disposable local fixture.

The six timestamps in `at_us` are monotonic microseconds from the start of that case. They mark receipt, decoding, decision, authorization, controller return and feedback read. A stopped controller also returns, so consult its outcome for delivery status. The source-to-arrival cost measures an in-process handoff. Screenshot acquisition and OCR inference have separate counters. Mouse dispatch measures a Playwright round trip. The browser-side event duration measures capture through bubbling, including the fixture's synchronous application handler, at the browser timer's resolution. That duration overlaps dispatch. Feedback read measures the return from the controller through the independent state read. These timings cover this fixture and exclude physical display, network and audio latency.

## Live model command source

Pass a freeform Notes goal with `--request` and separately approve pinning exactly one note with `--approve-note`. The simulator supports Coral, Fern and Quartz. Custom requests must explicitly ask to pin one named note or keep it at the top and match the approved title. The CLI checks this before starting the model or simulator. The GGUF model receives the user's words and the available note titles. The gate uses the separate approval to require an exact Notes, approved title, Pin sequence and checks independent fixture feedback after each click. The receipt includes the request, approved title, raw model chunks and controller timings.

```sh
python -B -m streaming.model_stream --verify --request "Could you keep Fern up top in my notebook?" --approve-note Fern --tessdata /usr/share/tesseract-ocr/5/tessdata --gguf /tmp/glide-qwen.gguf --llm-python /tmp/glide-llm-env/bin/python --out /tmp/glide-fern.json
```

Use `--field-notes` to verify four freeform requests in fresh simulator contexts. The run must pin Fern and Quartz from different phrasings, reject a Coral proposal when only Fern was approved, and stop during Coral's recapture before selecting or pinning it.

```sh
python -B -m streaming.model_stream --verify --field-notes --tessdata /usr/share/tesseract-ocr/5/tessdata --gguf /tmp/glide-qwen.gguf --llm-python /tmp/glide-llm-env/bin/python --out /tmp/glide-field-notes.json
python -B -m streaming.model_stream --replay /tmp/glide-field-notes.json
```

On Windows, run from the runtime root using the browser/controller Python environment. Adjust the model, interpreter and OCR paths to the installed dependencies.

```powershell
.\.glide-venv\Scripts\python.exe -B -m streaming.model_stream --verify --field-notes --edge --tessdata .\tessdata --gguf .\language\qwen.gguf --llm-python .\.glide-plan\Scripts\python.exe --out glide-field-notes-windows.json
.\.glide-venv\Scripts\python.exe -B -m streaming.model_stream --replay glide-field-notes-windows.json
```

The original scripted prompts and receipt format remain available through the default verification mode.

```sh
python -B -m streaming.model_stream --verify --tessdata /usr/share/tesseract-ocr/5/tessdata --gguf /tmp/glide-qwen.gguf --llm-python /tmp/glide-llm-env/bin/python --out evidence/duplex/stream-model-linux.json
python -B -m streaming.model_stream --replay evidence/duplex/stream-model-linux.json
```

The pinned local GGUF produces command records through llama.cpp streaming inference. A digest check precedes loading. In freeform mode the grammar allows the Notes route or an immediate end, with the note title chosen by the model. The live source sends incremental text chunks across a child process pipe. The host adds the session and sequence numbers and dispatches a complete newline-delimited command as soon as the independent rule and one-use approval permit it. Model generation continues during controller work. A successful run must verify its first application click before the model emits the end record.

In the original three runs, the prompts specify the exact clicks. The second cancels during recapture, and the third asks for Coral with Quartz approved. Each rejection terminates the producer and closes its browser context. Replay reconstructs command lines from chunks, checks the application outcome and checks causal timing across processes.
