# Reviewed web app control

Open a standalone HTML application in a fresh Chromium window. The controller discovers named, visible buttons, text fields, checkboxes, radio buttons and single-select menus in the selected page. It reviews each instruction against the currently rendered controls, including controls revealed by earlier steps.

From the runtime directory, use the Python environment containing Playwright and its Chromium installation.

```sh
python -m native.web_control.driver
python -m native.web_control.driver --file "./planner.html"
python -m native.web_control.driver --url http://127.0.0.1:8080/planner
```

Without arguments, choose a file in the native file picker. On Windows, add `--edge` to use an installed Microsoft Edge. The source must be a trusted, non-sensitive, self-contained HTML page under 4 MiB. The URL mode reads one explicitly selected loopback HTTP document, without cookies or redirects. Both modes operate on a disposable offline copy. External assets, backend requests and saved changes are unavailable. The page can run embedded JavaScript and use inline CSS.

1. Read the available control labels and select options shown above the application.
2. Enter an instruction, for example `click "Open preferences" then select "Plum" from "Window tint" then fill "Caption" with "Evening" then click "Record" and see "Recorded"`.
3. Choose **Review**. Inspect the next step and choose **Run this step**. Glide checks the result and resolves the next requested control against the updated page. Approve each step individually.

Labels match exactly, ignoring case. Quote labels and values with straight double quotes. A request accepts up to eight steps. Fill and select verify the resulting value. For a click that changes text, add `and see "Recorded"` to check that the exact text newly appears in view. A click without that clause needs an observable change in the set or state of eligible controls. A missing result stops the sequence after the click.

Escape, Stop, manual input in the app, switching away from the visible window, changed app state before execution, or the 45-second review timeout invalidate approval. An off-screen, covered, disabled, ambiguous or unavailable target cannot be executed. File controls, submission buttons, links and recognized credential or other sensitive fields are excluded. Field recognition uses HTML metadata and label heuristics. Use a page whose contents and actions you already trust.

The sandboxed app frame has an opaque origin. The browser loads the one supplied HTML payload through a route handler, closes new pages, blocks further requests and runs without an existing browser profile. Actions use synthetic DOM events. Applications requiring trusted hardware events, server state, shadow trees or additional resources need another adapter.

## Verification

```sh
python -m native.web_control.driver --verify --headless
xvfb-run -a python -m native.web_control.driver --verify
```

The headed test moves focus to a second window. Both runs exercise the review UI, a dynamic four-step sequence, stale and ambiguous controls, manual intervention, unchanged results, sensitive controls, and a loopback request counter. Linux installations with Xpra also fill the Port field in the shipped Xpra connection form. No Xpra connection is made.

## English requests with a local GGUF

Supply `--model` to enable unquoted English for one action at a time. The included pottery palette is a disposable app with a button, a menu, and two similarly named fields. Try these requests in order, reviewing and running each one individually.

1. `Could you tap the swatches button?`
2. `For the glaze tint, I would prefer Mulberry`
3. `I would like you to put Evening firing in the kiln caption field`

The planner passes the instruction and visible control labels and option names to a fresh local Qwen2.5-1.5B-Instruct Q4_K_M process. The worker checks the existing Glide model digest. Its output grammar allows only controls of the requested kind, menu values named in the request, or a refusal. The controller checks that the request identifies one eligible action, copies field text from the instruction, and compares the current page to the original snapshot. Partial names work when the words identify a unique control. Unsupported phrasing, unknown options, ambiguity and negation can leave Run disabled. English planning uses up to 480 characters and 64 visible choices within the model context. The original quoted sequence syntax is available with or without a model.

On Windows, from the runtime directory with the Glide language setup installed, open the example in Edge. PowerShell accepts this command on one line.

```powershell
.\.glide-venv\Scripts\python.exe -m native.web_control.driver --edge --model .\language\qwen.gguf --planner-python .\.glide-plan\Scripts\python.exe --file .\native\web_control\palette.html --request "Could you tap the swatches button?"
```

`--request` only fills the instruction box. Click **Review**, inspect the proposed control and value, and click **Run this step** to apply it. Omit `--planner-python` when the Python used to launch the browser already has the Glide language dependencies.

For live model and browser verification on Windows, run the following command.

```powershell
.\.glide-venv\Scripts\python.exe -m native.web_control.driver --verify-model --edge --headless --model .\language\qwen.gguf --planner-python .\.glide-plan\Scripts\python.exe
```

Run the same live checks on the Linux development box with the two installed Python environments.

```sh
/tmp/glide-env/bin/python -m native.web_control.driver --verify-model --headless --model /tmp/glide-qwen.gguf --planner-python /tmp/glide-llm-env/bin/python
```

Plain `--verify` runs the original browser checks. `--verify-model` additionally exercises the live GGUF for partial names, option selection, literal text entry, and stale reviews, plus the Xpra Port field when that form is installed.

## Choose a button by voice

The development build can propose one click from a spoken location request. Install the [local speech dependencies](../../voice/SETUP.md) with Playwright in the same Python environment. Supply both the English Vosk model directory and a supported local Whisper .bin file. The practice journal needs no planner model. On Windows add `--edge`.

```sh
python -m native.web_control.driver --voice-demo --speech-model "$VOSK" --question-model "$WHISPER"
```

1. For automatic turn detection, choose **Choose button by voice**. If you pause to think, first check **Wait for Done speaking**. Grant microphone access to the review window when prompted. Wait for **Listening…** before speaking.
2. Say “Show the menu, actually the toolbar”. In automatic mode an amber dashed outline is a guess and may be wrong. In manual mode, take a pause if needed and choose **Done speaking** within 18 seconds. This switches off the microphone and sends the complete turn for local review. If local checks agree on a unique eligible button, a green outline marks the proposal.
3. Check the exact button. Choose **Run this step** to click once or **Stop** to discard it. Keyboard focus starts on Stop. Press Shift+Tab to reach Run. The journal should reveal Bold, Italic and Center text. A changed page invalidates review. If no control changes after a click, inspect the application before retrying.

**Choose from list** opens the current visible, uniquely named buttons without using the microphone. Select a name to review its green outline, then use **Run this step** to approve it. Escape or **Cancel** closes the list. The headless generated check runs with `python -m native.web_control.check_choices`. Add `--edge` to use Edge.

You can also start typing during a voice request. Typing switches off the microphone and invalidates the earlier request. Enter “Show the menu, actually the toolbar” and choose **Review**. Check the outline and approve only the button you meant. An earlier recognition that finishes late cannot replace this review. Run `python -m native.web_control.check_typed_repair` to exercise the handoff with a generated microphone track and a scripted late answer.

Replace `--voice-demo` with `--file PATH` for another trusted standalone HTML page. To use the launcher, add `--voice-web --speech-model PATH --question-model PATH` to its usual command. The one-shot attended check uses `--attended-voice` instead of `--voice-demo`. It offers **Enable microphone**, then turns the prompt green once samples arrive. Add `--direct-cue` to practice a direct request without a correction.

The parent streams 50 ms blocks of mono 24 kHz audio to local Vosk and Whisper. Voice capture expires after 30 seconds including setup. The app frame has no microphone access. The recognizer receives button names from the rendered page. The controller rechecks visibility, geometry, identity and page revision before approval. Voice supports ordinary English button names, up to 48 distinct names per view. Links, forms that submit, duplicate names and recognized sensitive actions are excluded. No voice result fills a field or automatically dispatches an action. This is a local HTML adapter. It cannot control a signed-in browser profile.

The automatic reviewer keeps listening during a short pause. If steady background noise causes it to cut off a correction, try **More time for pauses** before listening. It can add 600 ms and can combine two separate requests. Use it for one instruction at a time. **Wait for Done speaking** disables that option and lets you decide when the turn ends. In manual mode a timeout discards the turn. Both modes share a 30-second limit including microphone setup and review preparation. **Stop** or Escape discards a pending proposal even during decoding. Speech cannot cancel a click after approval. See [timing measurements](../../evidence/turns/README.md) and [the manual and automatic tests](../../evidence/review/README.md).

See the [replays and limitations](../../evidence/voice-action/README.md) for the offline journal and Vale simulator checks.

For an additional independent transcript, add `--review-parakeet DIRECTORY` to the voice command. See [optional local speech review](../../duplex/PAIRED_REVIEW.md) for model files, CPU costs and refusal rules. You still decide whether the proposed button should receive a click.

## Compare local decoders

For an optional one-utterance diagnostic run the following. Add `--edge` on Windows and `--synthetic` to run a generated input check without a live microphone.

```sh
python -m native.web_control.compare_voice --speech-model "$VOSK" --question-model "$WHISPER_BASE" --second-model "$WHISPER_SMALL"
```

Click **Enable microphone** to capture one 6.5-second practice sentence in memory. The local table shows endpoint and full-clip readings from two Vosk configurations and full-clip readings from two local Whisper models. No app action runs. Choose **Discard** to close without sending any words to the caller. **Share these test words** prints the six displayed readings, match flags and endpoint timing to the calling process. A terminal or remote session may retain this output. Only share if the readings contain just the scripted test. The diagnostic does not save or return audio.

Add `--private` to omit the sharing button entirely. The calling process gets no words, match flags or endpoint timing in this mode. Finish microphone setup and the short reading within five minutes. The review has its own countdown of up to six minutes. A nine-minute-thirty-second session limit shortens review if setup or decoding takes more than three and a half minutes. Discard, Escape and expiry all withhold the readings. A caller that sets a shorter process timeout can interrupt this flow.

Run the diagnostic with `--synthetic --private` to check Escape and the absence of a sharing button, `--synthetic --verify-discard` to check Discard, or `--synthetic` alone to check sharing with generated input. The test verifies that all six rows are present and that programmatic page clicks cannot select Share. Browser automation acting as a user can select Share. Use private mode if the caller should never receive words.
