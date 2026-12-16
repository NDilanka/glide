# Glide runtime architecture

Glide is a local computer-use runtime. A desktop assistant, an embedded application and a future MCP client should all request work through the same interface. The first job is to save one requested download while other rows are changing, without saving anything else. A second job is to search a background app without moving the user's pointer.

## Implemented action paths

The [alpha panel](language/README.md) is a local client. A constrained CPU classifier and typed argument extraction propose a list. User edits invalidate it. Approval consumes it once. The [host](language/runtime_host.py) checks every action before launching the first one and stops on an unverified effect.

For the simulated desktop, actions run through the Rust pixel controller on fixed word routes. Real document operations use a separate host-side application bridge and structural readback. They do not go through the Rust visual supervisor. The Rust app-scope example is a separate experiment. There is no general desktop permission in the panel.

## Boundaries and data flow

```text
 Native capture → privacy filter → permitted observation
                                            │
                                            ▼
                                     inference router
                                            │
                                      proposed action
                                            │
                                            ▼
 Local consent, scope, mode, Stop → local supervisor ← fresh view
                                            │
                         preview / app action / pointer
                                            │
                              independent effect check
```

This is the target design. The [roadmap](ROADMAP.md) tracks which parts are implemented. The local supervisor owns the permission lifetime. Models never receive an input handle, a resume control or authority to change the target.

### 1. Separate observation rate from model rate

The backend supplies surface identity, geometry, capture time and access status. The [stream](core/src/stream.rs) checks each sample before buffering. It holds one dispatched source and at most one waiting frame. Within an authorization period, a blocked worker keeps its slot until the caller returns or drops its ticket. A new authorization can proceed independently of an uncooperative previous worker. Hosts must separately bound worker resources. Cancellation cannot forcibly stop code already executing.

Identical visible pixels coalesce, ignoring row padding. Repeated queued images update the waiting timestamp. Existing proposals keep their original deadlines. A visible change invalidates the old answer even if the scene changes back. Stop, a capture gap or a provider switch invalidates pending authority. The stream checks monotonically increasing timestamps, including after a gap or resume.

The [vision code](core/src/vision.rs) computes the exact bounding rectangle of visible RGB differences against the last dispatched source. The changed-region strategy pads that rectangle and includes a caller-specified instruction region. The provider always receives the original text. Use full frames for tasks without a reliable context region. Any point outside the supplied image fails. The runtime adds the crop offset once, then validates **the entire surface** again before acting. Even unrelated animation can prevent progress under this conservative policy.

The first dispatch, missing history, changed geometry, invalid context, and regions covering at least 75% of the surface use a full view. After eight crops or two seconds since the last full dispatch, the next useful dispatch also uses a full view. Crop abstention forces a full view on the next sample, even on identical pixels. A full-view abstention waits for visible change. These are initial policies for the experiment. Capture count, dispatched payloads and verified actions are measured separately.

### 2. Select models by task

| Role | Input and result | Missing capability |
| --- | --- | --- |
| Planner | Goal and permitted task state into a proposed subgoal | Use a configured planner or report unsupported |
| Visual grounding | Instruction and approved RGB view into one point or abstention | Require a compatible vision adapter |
| App control | User-authorized app and native accessibility tree into numbered controls | Offer a separately permitted visual path |
| Speech and interruption | Consented audio into an instruction or immediate local pause | Text remains available |
| Optional verifier | Proposed operation and allowed context into additional reasons to reject | Local policy still applies |

The first adapter contract implements visual grounding only. It accepts trusted in-process adapters with a declared version, capabilities and locality. Only local, single-frame grounding is accepted today. A local-only session must never fall back to a hosted provider. Future hosted use requires separate destination and data consent. Voice and screen streaming are independent capabilities. Support for a planner API alone does not establish support for either.

The [provider API](core/src/provider.rs) binds requests to a permitted observation. An adapter translates its native response into one typed proposal, an abstention or a bounded error. In-process calls associate the response with its specific request by construction. The supervisor stamps the frame ID, expiry and authorization, outside the adapter. The [offline wire tests](core/src/wire.rs) cover a separate protocol. No socket is part of this interface.

### 3. Keep modes separate

| Mode | Allowed effect | Required isolation |
| --- | --- | --- |
| Preview, default | Report the checked point and consume the permit | No input call. Switching to execution requires a fresh observation. |
| Background, isolated fixture | Act on a named control in an explicitly selected app | Preserve foreground app and pointer. Deny if app identity, control identity, permission or isolation is uncertain. Never silently move to foreground control. |
| Foreground, planned | Use visible pointer and keyboard under a local grant | Require reliable takeover, visible Stop and exact local confirmation for consequential effects. |
| Fixture execution | Post a single click on the disposable X server | No path to the user's display. Only enabled explicitly in the demo. |

For app actions, capture a table of opaque element IDs tied to a specific process instance, window and observation. Immediately before use, re-read identity, role, label, bounds and enabled state. A stale element cancels the action. Re-grounding requires a fresh proposal. Keep this optional path out of the pixel-only benchmark.

The [app-scoped supervisor](core/src/app_scope.rs) takes text from the trusted caller and exposes only numbered, shareable labels to the proposer. Dispatch requires the original session, permission, generation, window and control metadata. The observer must identify a different foreground window and verify the resulting transition, including focus and pointer event revisions. The [Tk bridge](background/README.md) is a cooperating application on a private display. Production operating-system adapters remain open.

### 4. Cancellation is local

- Stop can revoke authority while an adapter is blocked. It does not wait for a model, network response or speech transcript. Discard late results even when an adapter ignores cancellation.
- Switching providers pauses the session. A new provider, reconnect or idle timer cannot authorize input. Resume requires a deliberate local decision and a new observation.
- Never retry an ambiguous effect blindly. Recheck the application state. Release only input held by the agent. A committed OS event may already have taken effect.
- The current in-process contract assumes trusted code. Isolate external adapters before accepting untrusted plugins. An SDK or MCP integration must use the same checks as the desktop assistant.

## Voice steering

The [streaming milestone](ROADMAP.md#streaming-audio-and-vision--december-16-2026) has its own [provider interface](duplex/stream_types.py). A view carries its revision, clean PNG and unique OCR labels. Audio arrives in 50 ms packets of 24 kHz mono PCM16. The host assigns the revision and checks packet sequence. The [controller](duplex/steering.py) permits at most 24 queued packets, rejects gaps and clears previews when the view changes. A provider receives a new lifetime for each enabled view. During a recognition call, Stop can retire that lifetime and clear the visible result without waiting for the provider. Data already sent to a hosted service cannot be recalled.

Only the viewer draws a provisional or final highlight. The selected label must match exactly one line in the current view. No streaming provider receives a desktop input handle. This experiment is separate from the reviewed-action supervisor and the optional single-image Realtime path.

## From speech to a reviewed file

The [local button reviewer](native/web_control/voice_review.py) and [file queue](sim/downloads/driver.py) share a [turn reader](duplex/review_stream.py). The user chooses automatic timing, extra time for noisy pauses or an explicit finish gesture before recording. A sealed recording cannot accept new packets. The optional [third decoder](duplex/paired_review.py) can withhold a disputed request. A current visible choice still requires a separate approval. Starting a new turn, typing or stopping invalidates callbacks from the previous request.

The [file supervisor](sim/downloads/supervisor.py) ties one selection to one destination, checks the bytes and publishes without replacing an existing name. Practice uses a real browser transfer. In [selected file mode](sim/downloads/source.py), Python opens only the chosen originals and verifies their identity and content again. The browser displays names and destination metadata. File contents stay with the host. Pausing revokes the save and can retain a candidate for a fresh review. A [document follow-up](sim/downloads/followup.py) uses one previously saved practice sample and requires another approval for the new output.

## Lessons from Freefall

The [reviewed revision](https://github.com/walidboulanouar/freefall/tree/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc) informed the design. Glide keeps an independent implementation.

| Observed design | Glide decision and test |
| --- | --- |
| [Separate planner turns](https://github.com/walidboulanouar/freefall/blob/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc/src/freefall/brain/loop.py#L413-L486) and [paced live frames](https://github.com/walidboulanouar/freefall/blob/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc/src/freefall/live/agent.py#L215-L256) | Declare input capabilities explicitly. Test slow inference against a changing queue, with the same model and prompt across observation strategies. |
| [Targeted app operations](https://github.com/walidboulanouar/freefall/blob/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc/app/Sources/FreefallClient/Executor.swift#L347-L383) | Prioritize background app control before voice. Verify the selected app changed and all other apps, focus and the physical pointer stayed untouched. |
| [Local interruption handling](https://github.com/walidboulanouar/freefall/blob/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc/app/Sources/FreefallClient/ClientSession.swift#L575-L608) | Exercise cancellation before, during and after inference, including provider replacement and a delayed answer after resume. |
| [Independent task checks](https://github.com/walidboulanouar/freefall/blob/c1bfb38e422251cf3b04aecb8d99c80aa6b8e3dc/src/freefall/bench_live.py#L263-L281) | Measure observation age, inference, dispatch, delivery and verified effect separately. Include timeouts, strays, false refusals, cancel latency and cost per verified completion. Do not log raw screen or microphone data by default. |
