# Windows and Linux development results

The public alphas remain unchanged. These checks cover the development branch. Run `python3 -B -S eval/audit_duplex.py` from the runtime root to validate the saved JSON and JSONL, including the known misses and initial timeout. Run `python3 -B -S -m unittest eval.test_audit_duplex` to exercise the audit. The audit checks internal consistency. It cannot authenticate a device or reproduce a participant's actions.

## Attended Windows input

| Cue | Cue to receipt | What happened in Notes |
| --- | --- | --- |
| Pointer, first check | 5,767 ms | The controller timed out first. The input was detected but the cause of the stop is inconclusive. |
| Space | 920 ms | The controller stopped before Pin. |
| Ctrl+Alt+Shift+F10 | 1,645 ms | The controller stopped before Pin. |
| Pointer, separate retry | 279 ms | The cancellation was latched before the controller attempted the final step. It stopped before Pin. |

Every trial opened Notes and selected Coral. None delivered Pin or proceeded to Archive. Timings include human reaction. In the [first run](attended-windows.json) the cue came during recapture. In the [retry](pointer-windows.json) the check waited for the cue before starting the final controller's four-second deadline. This demonstrates a latched refusal. A pointer race during recapture remains unmeasured.

[Windows activity cancellation](../../native/takeover.py) samples the current session's [last input timestamp](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getlastinputinfo) after approval, polls every eight milliseconds and checks again when the host reads the stop flag. The interval is a scheduling request. Equal timestamps, late input and already delivered actions limit what can be stopped. [Synthetic Windows](takeover-windows.json) and [Linux](takeover-linux.json) activity tests show that a stopped run stays stopped and a fresh review can succeed.

**Spoken cancellation remains unreliable.** The [physical Windows check](voice-attended-windows.json) recorded one interruption across three attempts during playback. Trials one and three registered near matches. All trials had voiced frames, playback attenuation requests and zero reported capture gaps. Signal and recognition summaries cannot identify exactly which words were heard. No microphone recording, transcript or desktop image is included. Use a manual stop.

- In [paired Windows replay](voice-windows.json), a filtered second pass improved the playback challenge from 5/7 to 6/7 with one false interruption in ten controls. The noisy Cancel suite rose from 2/3 to 3/3 with zero false interruptions in twelve controls. The holdout remained 3/4 with two false interruptions in 22 controls.
- In the [Linux replay](voice-results.md), changed voices gave only 1/8. The [optional pause setting](../../voice/PRECAUTION.md) raised that to 4/8 at the cost of 16 false pauses in 42 controls. It starts off. [Keyword corroboration](../../voice/experiments/NEAR_KEYWORD.md) is a separate offline experiment.

## Software checks

| Test | Linux | Windows | Scope |
| --- | --- | --- | --- |
| [Motion fixture](../../eval/matched/README.md) | [9/9](matched-linux.json) | [9/9](matched-windows-repeated.json) | Appearance, relocation and cancellation across three seeds. No stray or late clicks. Six deliberately bad controls checked on each host. |
| Visible cue to selection | 55.85 ms median, 90.8 ms p95 | 72.75 ms median, 173.5 ms p95 | Six positive selections per host. Browser clock, scripted operator, Glide pixel locator. |
| [Live model command stream](../../streaming/README.md) | [3/3](stream-model-linux.json) | [3/3](stream-model-windows.json) | Completed the approved Quartz sequence, stopped during recapture and refused an unapproved Coral request. |
| First verified click / model end marker | 4.413 s / 6.219 s | 12.339 s / 17.285 s | One successful cold run per host. The prompt specifies the sequence. Generation overlaps delivery. |
| Rule and GGUF decisions | [7/7](stream-linux-gguf.json) | [7/7](stream-windows.json) | Scripted command producer with a separate model veto. Also see [Linux rule only](stream-linux.json). |
| [Local planning service](../../service/README.md) | [4 cases](service-check-linux.json) | [4 cases](service-check-windows.json) | Completed, clarified and discarded a partial plan, cancelled an active and a queued request. Cancellation acknowledgment took 0.6 and 6.8 ms respectively. |
| [Local web app](../../native/web_control/README.md) | [8 headless](web-linux.json), [9 headed](web-headed-linux.json) | [7 headless](web-windows.json) | Dynamic controls in offline copies, including the installed Xpra form on Linux. Synthetic DOM interactions. |
| [Conversation](../../duplex/SESSION.md) | [18 updates](session-linux.json) | [18 updates](session-windows.json) | Synthetic microphone input including an addressed question, generated images, OCR, revision, stop, model output and OS speech to a simulated speaker. Changed or missing pixels retired stale proposals. |

All six choices passed sequential startup checks on [Linux](launcher-linux.json) and [Windows](launcher-windows.json). The browser launcher check uses a generated stream and a literal responder. The separate session test runs the pinned local GGUF. Neither uses a live microphone or a physical window picker. Edge initially kept the first generated frame. The check now explicitly requests the changed frame and uses software rendering during verification. A subsequent simultaneous launcher test timed out loading a web frame. The check now opens panels sequentially and gives that frame up to 15 seconds to load.

## Scope compared with Freefall

This is an implementation inventory against [Freefall's 14 documented feature groups at 98e1c32](https://github.com/walidboulanouar/freefall/blob/98e1c3279f3461b33b78219e845ab64a439cf6e6/README.md#features). Count a core capability when a user-facing Glide path demonstrates the central behavior. Partial includes narrower environments, experiments and prototypes. The inventory counts three core capabilities, ten partial and one missing. It does not measure relative quality, full compatibility or speed.

| Group | Glide status | Boundary |
| --- | --- | --- |
| Native macOS app | Partial | [Menu bar source](../../native/macos/companion/README.md) and tested Python protocol. AppKit build and permissions await a Mac. |
| Spoken replies | Core | Cancellable local OS speech after a complete answer. No incremental speech synthesis. |
| Model choice | Core | Pinned local weights and local OpenAI-compatible streaming endpoint. Provider breadth is limited. |
| Continuous screen | Partial | Shared window or tab OCR and change detection. No desktop-wide multi-monitor tracking. |
| Voice input | Core | Live input, WAV tests, addressed questions and constrained revisions. Physical interruption reliability remains poor. |
| Instant commands | Partial | Deterministic scoped commands in the editor and local web app. No general global shortcut grammar. |
| Commands during generation | Partial | Live model producer in an approved Notes sequence only. |
| Typed decision model | Partial | Separate binary model veto for simulator state. No general risk classifier. |
| Realtime and computer-use providers | Missing | No native Realtime, Gemini Live or Gemini Computer Use integration in this path. |
| Live mode | Partial | Continuous OCR, local text generation and voice. No general action tools in conversation. |
| Six clocks | Partial | Detailed timings on the streaming fixture. No uniform timing across all adapters. |
| MCP | Partial | [Review tools](../../sdk/README.md) return proposals. |
| Brain server | Partial | Local stdio service for planning and cancellation. No shared audio/video server. |
| Background operation and takeover | Partial | Windows session input, emergency shortcut and scoped foreground checks. No general background operator. |

The neutral browser fixture has no paired Skydive observations. No Mac was available. [Remaining qualification work](../../PARITY.md) includes real applications, live speech, Apple hardware and a controlled comparison.
