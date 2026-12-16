# Local voice and screen review

For the new independent, read-only pointer with live corrections, see [Voice steering](STEERING.md). The microphone and provider choices below apply to Live conversation.

The session accepts a typed or locally recognized draft while sampling a user-shared pixel source. The default responder reads up to three visible lines for a general screen question. For label lookup it looks for the last word of the draft in OCR lines. A unique match produces a review card. The optional local GGUF worker chooses a visible line and streams its answer. A review card identifies text in the shared view and has no execution handler.

## Open the panel

Choose **Live conversation** in the [launcher](../LAUNCHER.md). Select **Share a window** and choose one non-sensitive window or tab. The panel refuses monitors and shared audio. It samples a preview up to 1280 × 800 pixels at approximately four frames per second and runs local English OCR. Motion or a blinking caret can invalidate the current reply. A local model can misinterpret instructions in visible text. Use the highlighted line to check the answer.

Type a question or turn the microphone on and say “Glide, what is on the screen?” While idle, only this session accepts confident, completed questions addressed to Glide starting with what, where, which, how, why, when or who. The session can also recognize hands-free draft phrases. It can answer or mark a line but has no action dispatcher. Spoken replies play after generation finishes. **Stop reply** leaves the session open. **End session** or Escape drops the shared stream, clears the displayed text and closes the audio session. Reopen the panel for another session.

Run `python -B -m duplex.room --verify --tessdata PATH` to check the UI with a generated video stream and literal label matching. Add `--edge` for Windows. This check never enables the microphone. The separate model check below exercises the speech and GGUF components.

## Talking over a reply

Turn on **Microphone** and **Spoken replies** separately. Under **When I speak over a reply**, choose a behavior.

| Selection | Result |
| --- | --- |
| Lower volume | Default. Temporarily reduce playback when the microphone level rises. |
| Quiet the reply | Detect speech after echo filtering and interrupt the active reply. The displayed answer stays visible. |
| Quiet and answer my question | Interrupt the reply, decode one question locally, and start a new local turn if accepted. |

Try sharing a window showing a few lines of sample text. Type “What is on the screen?” During the spoken reply ask “Where is the menu?” without saying Glide. Between replies, start spoken questions with “Glide”. Use **Edit question** to correct the last question or **Type missed question** to enter one that Glide missed. **Ask locally** submits the edited text to the local responder. It leaves the separate text box for remote previews untouched. The optional GGUF can answer more broadly than the literal text reader. A question can produce an incorrect answer.

This is experimental. Anyone nearby could trigger it. On a speech onset, the recognizer uses up to 500 ms of recent echo-filtered audio in memory to preserve the beginning of the question and processes at most eight seconds in total. It accepts one completed question per interruption. Changing the mode, losing the microphone, stopping the reply, replacing the turn or changing the shared view invalidates an unfinished question. The follow-up never inherits a remote send approval. The session has no desktop action dispatcher. Keep Stop and Escape available.

A separate worker decodes the question so that Stop can continue listening. A short, uncertain question can receive a second reading at 95% speed. With an [optional local verifier](../voice/SETUP.md#optional-question-verifier), **Review wording** can offer an uncertain transcript for editing. Read it carefully. It can contain incorrect words. Glide waits for **Ask locally** before using a suggestion. **Discard** clears the edit field. A replacement turn, a changed view or Escape clears the correction.

Add `--question-model PATH --cross-check` to the launcher or panel command to require two local recognizers to agree on spoken interruptions. This takes more processing time and can leave more questions for you to review. Changing the microphone, spoken replies or interruption mode discards an unfinished review. Wait until the microphone has closed before restarting it. See the [cross-check results](../evidence/generalization/README.md).

To use the experimental single-decoder path, start with `--question-model PATH --direct-questions` using the [local Whisper file](../voice/SETUP.md#optional-question-verifier). Select **Quiet and answer my question**. Ask a short descriptive question in one breath. Glide waits for about 600 ms of quiet or steady background sound. A pause that long can split a sentence. The audio sent to the local decoder must fit in four seconds including the lead-in. Check the wording even when Glide answers automatically. The separate Stop listener stays active. For review-only speech, use the same flags with a [pinned Parakeet folder](../voice/SETUP.md#optional-question-verifier). Select **Quiet and draft my question**. Choose **Review wording** to check the transcript, then **Ask locally** to submit.

See the [transcription comparison](../evidence/transcription/README.md), [interruption measurements and reproduction steps](../evidence/conversation/README.md) and the [comparison with Freefall](../voice/FREEFALL.md).

## Optional OpenAI image review

Set `GLIDE_OPENAI_API_KEY` privately in the process environment, install `websockets==17.4` in the runtime interpreter and start `python -m duplex.room --tessdata PATH --realtime` or add `--realtime` to the launcher. Use **Review for OpenAI** to inspect one RGB PNG of the shared view and a typed question. Confirming sends those contents to OpenAI. Provider charges and data policies apply. Discarding keeps the request local. Each preview is single-use, expires after 45 seconds and requires matching pixels and question. Stop cannot recall data already transmitted. Microphone audio stays local.

This experimental adapter uses the [Realtime client event protocol](https://developers.openai.com/api/reference/resources/realtime/client-events) with [gpt-realtime-2.1](https://developers.openai.com/api/docs/models/gpt-realtime-2.1) for a text reply. It offers no tools or action dispatcher. Run `python -m duplex.check_realtime --tessdata PATH` for the scripted WebSocket and browser test. Add `--edge` on Windows. The separate `--hosted-synthetic` check sends a generated image and question to the provider and may incur charges. Only the scripted transport has been verified.

## Desktop integration

```python
from duplex.session import DuplexSession

session = DuplexSession(model_path=vosk_dir, tessdata_path=tessdata_dir)
session.start_screen(shared_pixels, interval=0.4)
session.enable_microphone(consent=True)
session.set_speech(True)
session.submit("find Atlas")
```

Supply a thread-safe `shared_pixels()` function returning a PIL image from the selected surface or `None` if the current pixels are unavailable. Capture and OCR run on a worker. Identical full-resolution RGB pixels reuse the last reading. A pixel change, including a change with identical OCR, retires the old turn. The next OCR result comes from the changed frame. An absent frame clears the reading and a new draft can start after pixels return. Changes between samples can go undetected.

Call `poll()` on the UI thread to receive immutable events in order. A `screen` event carries the complete reading. A `draft` starts a turn, `text` carries the cumulative answer and `tool` carries a `ReviewTool("review_line", target)` that must identify a line in that turn's reading. `done` marks the end of generation. Clear the displayed proposal and answer on `stale` or `cancelled`. `ready` reports microphone startup and `error` carries a brief diagnostic. The `turn` and `frame` fields identify each event's context.

The worker feeds the existing hybrid Vosk session. Try “download lemon” while idle, “Glide change to archive atlas” during generation or “Glide stop” during generation or speech. The microphone callback path sets the current turn's cancellation flag immediately upon recognition, before the UI polls. A revision starts a fresh draft. Spoken answers use local OS synthesis and the voice session's cancellable speaker path and echo reference. Audio consent and speaker consent are independent.

Use `disable_microphone()` to revoke capture, `set_speech(False)` to silence playback, and `stop_screen()` when screen sharing ends. A later `start_screen(...)` may use a new source. `cancel()` retires the current response. Call `close()` on dismissal. Session events, the OCR reading and the current draft live in memory. The OS speech backend renders a temporary WAV during playback.

## Local model

```python
from duplex.realtime_gguf import GGUFReview
from duplex.session import DuplexSession

provider = GGUFReview(planner_python, qwen_gguf)
session = DuplexSession(vosk_dir, tessdata_dir, provider=provider)
```

The isolated worker loads the digest-checked Qwen weights used by Glide's existing planner, with the same llama-cpp-python environment. It sees the draft and up to twelve OCR lines. A grammar restricts its proposed line to one of the supplied indices, or zero for no card. Text and line selections travel on different packet types. Each turn starts a fresh process, so cold model load contributes to latency. Replacing or stopping a turn terminates its worker. Model answers and OCR can be wrong.

## Device-free verification

From the runtime root, run the command below with the local speech and OCR model paths. The Windows runtime interpreter needs the preview and voice dependencies together. For a separate voice dependency directory, add that directory to its `PYTHONPATH`.

```powershell
python -m duplex.check_session --model C:\models\vosk-model-small-en-us-0.15 --tessdata C:\models\tessdata
```

Add `--planner-python PATH --gguf PATH` to exercise actual model streaming and grounded line selection. Pass `--output PATH` to write counts and pass flags as JSON. The check sends prerecorded voice through the microphone callback, generates image pixels, runs Tesseract, and routes OS-synthesized PCM into a simulated speaker. It establishes software integration. Physical microphone, loudspeaker, room acoustics, display selection and user permissions require an attended check on the target machine.
