# Glide implementation plan

**Design reference.** The [architecture](ARCHITECTURE.md) defines the boundaries between the desktop client, providers and local supervisor. Milestones 0–2 use synthetic inputs, private X11 displays and disposable files.

## Tested development scope

The [development results](evidence/alpha3/README.md) cover eight reviewed operations, native document workflows, window OCR, a disposable editor, local replies, model reuse and motion prediction. The [qualification matrix](PARITY.md) separates these tests from open goals. The [public alpha measurements](evidence/next/README.md), [earlier live measurements](evidence/live/README.md) and [instruction evaluations](eval/README.md) retain previous failures and conditions.

The [X11 fixture](fixture/README.md) now has a separate Stop window, guarded typing and vertical scrolling. [Wayland capture](native/platforms/README.md) is limited to a private headless compositor. The [Rust-supervised Windows test](native/WINDOWS_SUPERVISOR.md) uses a disposable WPF application and samples the foreground and pointer around dispatch. Desktop-wide physical takeover, general application control, macOS, physical Linux sessions, hosted model qualification and reliable live speech remain open.

## Product goals

Glide owns capture, privacy, the action queue, permissions and input. A model sees permitted observations and proposes an operation. A local supervisor alone can commit it. A user takeover cancels queued work. Resuming starts a fresh authorization period. No model, provider switch or reconnect can resume control.

The first experience to work toward is saving one requested download while a queue keeps changing. The user can change their mind, move the mouse, or pause at any point. A successful run saves exactly the requested file in the selected location and leaves everything else untouched.

The [moving queue](sim/downloads/README.md) runs six generated documents through a real browser. A change of request before the final save cancels the transfer. [Windows and Linux checks](evidence/review/README.md) cover reordering, delayed delivery and spoken replacement. Linux checks also cover pausing, pointer takeover inside the page, making a DOCX from a saved sample and copying an individually selected file. Next, repeat those checks in Edge and test an independent app with a changing queue. Desktop-wide takeover and unattended file management remain outside the scope of this panel.

## Streaming audio and vision · December 16, 2026

The [first implementation](duplex/STEERING.md) and [qualification results](evidence/steering/README.md) cover a read-only portion of this milestone. The goal is a provider-independent session that can follow changing instructions while the user is speaking. Keep local Whisper as an offline fallback for completed questions. The [public evidence and its limits](PARITY.md#how-skydive-handles-spoken-direction) explain why the desktop runtime should support direct audio input. Both prior physical Windows tests stopped playback on every attempt and accepted just one of three scripted questions per model. Those results motivate the work. They do not show that another model will fix the misses.

1. Stream timestamped audio and authorized visual observations through a common interface. Compare a hosted native audio and image model, a local multimodal model such as MiniCPM-o 4.5, and an offline streaming recognizer with OCR. Select the destination explicitly. Never switch a private local session to a remote service on error.
2. Separate the moment speech starts from the decision that the speaker is finished. Use semantic turn detection where supported. Allow mid-sentence corrections and pauses. Draft plans may change as new evidence arrives. First prove this with a temporary highlight in the viewer. A partial plan must have no authority to click, type or send.
3. Keep Stop, physical takeover and permission loss independent of model latency. Revoke pending output immediately, discard unheard speech from conversation history when a provider supports it and reject late proposals. Use new consent for a new provider.
4. Measure first useful preview, final intent, exact words, incorrect highlights, abstentions, stale output after correction, Stop latency and false interruptions per hour separately. Repeat identical synthetic audio across platforms and run physical microphone checks independently. Include changing screens, pauses and nearby conversation. Record hosted latency and cost independently of local tests.

Advance to reviewed desktop actions only after the read-only experiment demonstrates reliable intent, fresh targets and cancellation under load. A transport test does not qualify a model. A scripted run does not qualify a physical microphone. Publication remains on hold.

## Milestones in order

| Milestone | Work | Evidence required to advance |
| --- | --- | --- |
| 0. Isolated control loop (verified) | Rust core, pixel-only actor, one outstanding proposal, local Stop, Linux X11 fixture and offline message tests. | The fixture receives one centered click at each of three button positions. Stale, changed, duplicate, unauthorized and interrupted proposals produce zero clicks. Protected frames never reach the actor. No real desktop or GPU. |
| 1. Offline model interchange (verified) | Version the visual grounding API. Normalize text pixels and structured coordinates. Default to dry-run and reject unsupported capabilities before capture. | Run identical scenarios against both. Switch providers mid-request, drop the old answer, handle unsupported capabilities explicitly and preserve local policy. No provider-specific branches in the desktop client. |
| 2. Continuous observation (verified in isolation) | Keep capturing during inference, bound the queue to the newest useful observation, and test full frames against changed regions. Preserve instruction context, geometry and a full-frame fallback. | Simulate a late answer, obscured target, loading dialog and moving queue. Verify the resulting state independently. Measure missed transitions, unintended actions and time to a correct result. |
| 3. App-scoped background control (cooperating app verified) | Add a disposable two-window test app and opt-in accessibility targeting. Revalidate numbered controls. Verify results independently. Keep the pixel-only evaluation separate. | Search and open the requested result in the background. Check the correct app changed, focus and pointer stayed put, and a stale element or unavailable backend caused no effect. |
| 4. Local Linux preview | Add guarded typing and scrolling, trusted Stop controls, protected-surface checks and a local model. Qualify the native X11 path separately from the virtual test display. | Validate physical takeover, focus changes, permission loss, overlay exclusion, display scaling, installation and removal. Block configurations with unreliable takeover. No voice or remote runtime required for this release. |
| 5. Cross-platform and full-duplex | Qualify general foreground Windows control, macOS and Wayland independently. Add optional voice interruption, annotations, opt-in remote inference and model routing. | Publish a per-backend capability matrix, voice interruption tests, privacy and transport checks. A local-only session must remain local. |
| 6. Reproducible public release | Package the embeddable SDK, source, adapter guide, setup, fixtures, supported configurations and evaluation scripts. Test an optional MCP front end against the same permission and Stop rules. Maintain MIT source licensing and separate model and dependency notices. | A clean checkout works without private research, credentials or proprietary services. Another developer can add a provider using the public contract. |

## Continuous observation evidence

The [recorded trials](evidence/continuous.json) cover 32 paired queue layouts. Both strategies completed all 32 saves with zero missed required views and zero unintended clicks. The [reproduction instructions](DEVELOPMENT.md#matched-download-experiment) distinguish the CPU simulation from the [threaded X11 demonstration](fixture/src/continuous.rs). [Concurrency tests](core/tests/continuous.rs) include a 1,000-frame burst, stale results, loss of permissions, provider replacement and Stop during recapture.

A separate [CPU browser experiment](browser/README.md) verified 160 real downloads with no stray clicks. The fastest continuous median was 521 ms, versus 518 ms for the paired serial control. This advances the model and application tests. Physical operation, native accessibility, general model quality and competitive comparisons remain open.

## Desktop and background evidence

The [Desktop lab](sim/README.md) checked 96 scripted workflows and 60 interruption trials across Chromium on Linux and Edge on Windows. Fast serial capture had the lowest median completion time on both. Paced capture reduced frame count versus immediate resampling by about half. The experiment does not establish a speed lead over Skydive.

The [two-window fixture](background/README.md) verified background search and opening a specific result with unchanged foreground content, focus and pointer. The [supervisor](core/src/app_scope.rs) supports numbered proposals, independent effect checks and single-use authority. This proof uses an explicit application bridge, outside the pixel-only experiment.

The Windows accessibility adapter passed two-window checks on a disposable WPF app. Next, qualify independently developed applications and continuous physical preemption with the Rust supervisor. Exercise physical takeover in an attended, disposable session before enabling global input. Measure how often pacing misses brief changes. Keep the real foreground desktop out of unattended tests.

## Evaluation track

- Convert publicly demonstrated behavior into independent task specifications with initial state, user instruction, interruption, expected effects and failure conditions. Keep observations, inferences and measurements separate.
- Compare streaming to a tuned screenshot loop with the same model, prompt, inputs and scoring. Separately compare model changes. Count misses at the timeout and penalize stray clicks. Track median and tail latency, success, physical takeover, compute and cost.
- Verify finished work in a document editor, spreadsheet and offline browser queue. Check file contents and unintended changes independently. A faster click alone cannot qualify a release.
- The 10× reaction and 2.5× task-time goals are hypotheses against the baseline. Compare Glide directly with Skydive under matched conditions before claiming a win.
