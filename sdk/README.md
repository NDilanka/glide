# Glide review SDK and local MCP tool

From a runtime checkout, Python 3.11+ can produce a proposal for a person to inspect. The default example needs only the Python standard library and the included Glide planner.

```sh
python3 -m sdk.example "Archive Atlas, then pin Fern."
python3 -m unittest -v sdk.test_review
```

The example returns this in-memory review payload.

```json
{
  "status": "review_required",
  "actions": [
    {"verb": "archive", "target": "atlas"},
    {"verb": "pin", "target": "fern"}
  ]
}
```

## Embed in a Python application

```python
from threading import Event
from sdk import ReviewPlanner

stop = Event()
planner = ReviewPlanner()
proposal = planner.propose("Archive Atlas, then pin Fern.", stop=stop)
print(proposal)
```

Use one planner instance per serial caller. A second thread can set the event during inference. A stopped request raises `InterruptedError`. An unsupported request raises `language.provider.Refuse`. To review a fresh request after cancellation, create a fresh event. The SDK validates every action and rejects the whole proposal if any action is malformed or duplicated.

The weights-free provider recognizes explicit `archive NAME`, `pin NAME` and `download NAME` commands. Glide's existing parser also recognizes explicit PDF requests with quoted text. The language planner supplies the catalog, clause ordering and typed argument checks. The review payload carries no approval or execution capability.

## Use the local CPU model

With the planner's pinned Python dependencies and GGUF already installed, pass the file explicitly.

```sh
python -m sdk.example --model /path/to/reviewed.gguf "Please archive Atlas, then pin Fern."
```

The existing `language.planner.LocalModel` verifies the GGUF digest and runs inference on the CPU. This SDK exposes only local providers. The caller chooses the model at startup. The SDK does not search user directories for weights, download a model, or load the execution host. The setup guide and license notices cover the optional model. [Language setup](../language/README.md) · [Third-party notices](../THIRD_PARTY.md)

## Start the MCP server

Configure a local MCP client to launch Python with `-I -B` and the absolute path to `sdk/mcp.py`. For example, from the runtime root on Linux:

```sh
python3 -I -B "$(pwd)/sdk/mcp.py"
```

For model-backed planning, use the planner environment's Python executable and append `--model` followed by the GGUF path. The server uses newline-delimited UTF-8 JSON-RPC over standard input and output and negotiates MCP version `2025-06-18`. After `initialize` and `notifications/initialized`, `tools/list` returns one tool, `glide_propose_plan`. Its only argument is a printable instruction up to 640 characters.

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"glide_propose_plan","arguments":{"instruction":"Pin Fern."}}}
```

Read the proposal from the result's text content. The tool returns `isError` for a refused instruction. Send `notifications/cancelled` with the outstanding request ID to discard that request. The reader remains responsive to cancellation and ping during inference. The server accepts another planning request once the worker returns. Closing stdin cancels outstanding work.

This front end covers proposal and cancellation for Milestone 6. The desktop panel's separate approval and execution path remains outside the tool's capabilities.
