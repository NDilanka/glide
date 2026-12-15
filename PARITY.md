# Glide capability and qualification matrix

The launch is on hold. No matched Skydive run has been performed. The IDs identify behaviors in Glide's design plan. A passing test applies only to its stated environment. See the [current test results and Freefall coverage](evidence/duplex/README.md) and [milestone criteria](ROADMAP.md).

| Behavior | Evidence in this checkout | Remaining demonstration |
| --- | --- | --- |
| R01–03 · Perception and consent | [Find on screen](observer/README.md) reads one manually shared window or tab, with local cropping. Edge passed an attended window test. Whole displays and audio are refused. | Continuous scene understanding during unrelated application changes. Qualify native permission loss and reacquisition on each platform. |
| R04–05 · Foreground input and speed | [Workbench](native/workbench/README.md) supports reviewed pointer moves, clicks, dragging, typing, editor shortcuts and scrolling at selectable pace. [Writer](native/writer_x11/README.md) receives real shortcuts on private X11. | Several independently developed applications on ordinary, scaled, multi-monitor desktops with takeover tests. |
| R06–07 · Markup | [Live lab](live/ANNOTATIONS.md) resolves “that” to a highlighted control. Circles, arrows, notes, checklists and ink are removable per review frame. | A live overlay aligned to a changing application, with reliable pointer pass-through. |
| R08–10 · Interaction | [Local answers](language/README.md) stream text separately from plans. [Live conversation](duplex/SESSION.md) grounds typed and spoken questions in shared-window OCR with optional local speech synthesis. | Qualify natural spoken questions, long sessions, changing text and focus on physical devices. |
| R11–12 · Anticipation and timing | Loading local weights while typing is optional. [Moving-target trials](sim/motion/README.md) test bounded prediction with last-moment confirmation. | General temporal audio/video reasoning, interruption during partial speech and repeatable gains in real tasks. |
| R13–14 · Language, navigation and recovery | The planner supports eight operations with up to four per workflow. [Visual trials](live/README.md) explore disposable apps, verify effects and reject stale replay. | Unseen applications, references between applications, partial failure recovery and independent third-party task evaluation. |
| R15–17 · Interruption and cues | [Hands-free drafts and revisions](voice/HANDS_FREE.md), [claps](voice/CLAP_STOP.md) and two spoken Stop phrases are optional. Test audio can interrupt pending delivery. | Reliable first-attempt interruption in ordinary rooms, including playback. Measure misses and false interruptions per hour with multiple speakers. |
| R18–19 · Takeover | Escape, local Stop, workbench focus/input cancellation and [one Windows shortcut](native/STOP_KEY.md) cover bounded paths. Windows also supports opt-in session activity cancellation. [Attended pointer, Space and shortcut trials](evidence/duplex/README.md) stopped simulator work, including a pointer retry. | Repeat under load in independent apps and on other desktops. Measure any effects after cancellation. |
| R20 · Continuity | [Saved drafts](language/DRAFTS.md) support explicit save, recall and reset. Each reuse requires fresh review. | User-inspectable cross-session task context, scoped preferences and verified deletion. |
| R24–26 · Approval and privacy | The local dispatcher validates typed operations and consumes approval once. The window reader is read-only. Messages, payments and permanent deletion are outside this action set. | Independent assessments of provider boundaries, privacy, and authorization for any new effects before enabling them. |

## Additional development paths

The [local web app adapter](native/web_control/README.md) can inspect newly revealed controls in an offline HTML application and verify a reviewed action. The [streaming harness](streaming/README.md) bounds delivery to a single approved Notes sequence. The [local service](service/README.md) streams proposals to a client over private pipes. Its output grants no permission to execute.

## Conditions for a comparison

Use the same disposable tasks, device conditions, model settings where applicable, unedited time measurements and independent completion checks. Rotate run order. Count failed runs, late effects, unintended changes and manual interventions, including retries. Report tail latency alongside medians. Test both offline and attended physical environments. Keep comparisons between Glide modes separate from product comparisons.

The [macOS probe](native/macos/README.md) and [menu bar companion](native/macos/companion/README.md) have only protocol tests on Linux. The [matched browser fixture](eval/matched/README.md) has been exercised on Linux and Windows. A real Mac with a supported SDK and user permission is needed to build and run it, and a Mac with Skydive access is needed for the comparison. [Wayland](native/platforms/README.md) has a private compositor test. Neither backend is qualified for general desktop operation.
