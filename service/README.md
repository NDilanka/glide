# Local proposal service

A local app starts the server as a child, writes requests to stdin and reads events from stdout. The server launches Glide’s SHA-256-checked GGUF planner in the specified Python environment. It has no network listener, action dispatcher, microphone or desktop adapter. Each model worker handles one task and exits.

Run these commands from the runtime directory on Windows after Glide language setup.

```powershell
.\.glide-venv\Scripts\python.exe -m service.client --planner-python .\.glide-plan\Scripts\python.exe --model .\language\qwen.gguf "Archive Atlas, then pin Fern"
.\.glide-venv\Scripts\python.exe -m unittest -v service.test_service
.\.glide-venv\Scripts\python.exe -m service.check --planner-python .\.glide-plan\Scripts\python.exe --model .\language\qwen.gguf
```

The same commands work on Linux with the installed panel interpreter, planner interpreter and GGUF path. The client and server require Python 3.11 or later. The two checks cover the wire protocol and real-model streaming, queue order, clarification and cancellation. The CLI returns success when every requested task completes. It returns 1 if any task needs clarification, fails or is cancelled.

## Connecting an app

Import `Client` from `service.client`, create it with the planner interpreter and model paths, then call `task = client.plan(text)`. Call `client.receive()` on a single event-reader thread. Another thread can submit tasks or call `client.cancel(task)`. Display each `proposal` as a preview. Collect the steps for one task until its matching `complete` event, then present the entire plan to the app’s local approval flow. On cancellation, clarification, failure, disconnect, malformed event, or user edit, discard the affected previews. Once the local user requests cancellation, retire that task locally even if a completion event was already in transit. Close the client after the reader has stopped.

## Wire protocol

Start `python -m service.server --planner-python PATH --model PATH`. Send one UTF-8 JSON object per line, with a final newline. The maximum line size is 8,192 bytes. Open a session using `{"op":"open"}`. The server returns an `opened` event with a fresh `session` identifier. Each subsequent command supplies that identifier and an integer `seq` starting at 1 and increasing by exactly 1. A recognized session consumes an in-order sequence number even if its command is invalid. Replays and gaps are rejected. Session identifiers expire when closed or disconnected.

| Command | Additional fields | Result |
| --- | --- | --- |
| `plan` | `text` | `queued` with the command’s sequence number as its task ID |
| `cancel` | `task` | `cancelled` for an active or queued task |
| `close` | none | `closed` for a session with no pending work |

A task reports `started`, zero to four `proposal` events with a one-based `index` and a validated Glide `action`, then a terminal event. Each event carries the session and task ID. A successful `complete` carries the count. A `clarify` or `failed` carries the reason. A queued task can be cancelled before it starts. Protocol errors use a separate `error` event and echo the recognized session and provided integer sequence when available.

The service supports eight sessions per process and eight pending tasks per session, including the active task. Each session runs in submission order. Two model workers can run concurrently across sessions. The inference deadline is 120 seconds once the worker slot is available. The app must continuously drain stdout. Closing stdin revokes all sessions, clears pending work, and reaps active workers before the server exits.
