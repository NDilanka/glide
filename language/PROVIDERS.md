# Glide model providers

Glide uses the pinned Qwen2.5 1.5B Instruct GGUF in-process by default. Model inference proposes text. Glide validates the proposed operation and its arguments locally before making a plan available for review.

Run the local planner from the runtime directory with the existing planner environment and pinned model file.

```bash
printf '"Archive Atlas."\n' | python -I language/planner.py --model /path/to/pinned-model.gguf
```

Use an OpenAI-compatible Chat Completions server by explicitly choosing the `openai` provider. The base URL is the API prefix, typically ending in `/v1`. Glide appends `/chat/completions` and uses the model identifier configured by the server. A server bound to loopback can run offline.

```bash
printf '"Archive Atlas."\n' | python -I language/planner.py \
  --provider openai --base-url http://127.0.0.1:8080/v1 --provider-model local-model
```

For hosted inference, supply the HTTPS base URL and `--allow-hosted`. Glide sends planner instructions and any text observations supplied by the caller to that endpoint. Set `GLIDE_OPENAI_API_KEY` in the planner's environment if the endpoint requires a bearer token. This token has no command-line flag. Glide uses the OS TLS trust configuration and connects directly without following redirects. Plain HTTP is confined to numeric loopback addresses.

The compatibility target is a streaming Chat Completions server with `stream: true`, the legacy `max_tokens` request field, temperature zero, and text deltas ending with `finish_reason: "stop"` and `[DONE]`. The JSON interface additionally requests `response_format: {"type":"json_object"}`. Check that the selected hosted model accepts these fields. Context limits, behavior, and proposal quality vary by model. [Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

## Local fallback for connection failures

With an explicitly selected chat endpoint, add `--fallback-model PATH` to use a pinned local GGUF if the first model connection fails before any response bytes arrive. This works with `language/planner.py` and the language review panel. The chat endpoint remains the first destination for each submitted request. A hosted endpoint still requires `--allow-hosted`.

```bash
printf '"Archive Atlas."\n' | python -I language/planner.py \
  --provider openai --base-url http://127.0.0.1:8080/v1 --provider-model local-model \
  --fallback-model /path/to/pinned-model.gguf
```

The fallback covers connection failures such as a refused TCP connection, an early disconnect, or a connection deadline reached before response bytes arrive. An HTTP error, partial response, provider refusal, malformed model output, or locally invalid plan ends the attempt. A connection failure later in a multi-operation request also ends the attempt if the primary already returned a model reply. The fallback uses the same explicit-action checks, and the panel still requires approval after validating the complete proposed plan. The panel supervises the fallback subprocess separately so Stop or a changed instruction can cancel planning before dispatch or discard the result.

To verify the production subprocess path without a listening endpoint, set `GLIDE_TEST_GGUF` to the pinned file and `GLIDE_TEST_PLANNER_PYTHON` to the Python executable with `llama-cpp-python`. Then run the boundary tests with the main runtime Python. The real-model case reserves a non-listening loopback port and verifies that the local result reaches the plan review boundary.

```text
python -m unittest discover -s language -p test_boundary.py
```

The transport tests exercise loopback failures without model weights.

```text
python -m unittest discover -s language -p test_provider.py
```

## JSON generation from observations

`planner.LocalModel` and `provider.OpenAIChatModel` implement `generate_json(system, request, *, grammar, limit=256, stop=None)`. Use `system` for trusted task instructions and `request` for the text available to the model, including observations. The local model constrains generation with the supplied GBNF grammar. The HTTP provider requests JSON objects and checks the completed reply locally. Both return a decoded object and reject invalid or ambiguous JSON, including duplicate object members. Callers must validate each returned field and confirm that the proposed action is available in the current observation before showing it for approval or dispatching it.

A `threading.Event` can cancel either provider. The HTTP client closes the active connection on cancellation and has a 45-second total deadline by default. Local cancellation is observed during token generation and after prompt evaluation. A cancelled result raises `InterruptedError`. Invalid or incomplete inference raises `Refuse`, which the compatibility planner turns into an empty plan and a clarification.

## Verify on desktop or CI

Use the existing planner interpreter and pinned model. The self-contained smoke test runs local inference and real streamed HTTP inference with a temporary server on a loopback port. It checks a catalog plan and a JSON action derived from an observation. The server closes before the command exits.

```bash
python -I language/provider_loopback.py --model /path/to/pinned-model.gguf
```

The standard-library provider tests cover rejected and incomplete replies, cancellation, and redirect refusal. The optional smoke tests can exercise an existing local GGUF or independently running HTTP model server.

```bash
python -m unittest discover -s language -p test_provider.py
GLIDE_TEST_GGUF=/path/to/pinned-model.gguf \
GLIDE_TEST_CHAT_URL=http://127.0.0.1:8080/v1 GLIDE_TEST_CHAT_MODEL=local-model \
  python -m unittest discover -s language -p test_provider.py
```

The Linux verification exercised the pinned 1.5B model in-process and via a loopback `llama_cpp.server`, plus a different Qwen2.5 0.5B Instruct GGUF on a separate loopback server. Both HTTP servers produced the expected plan and JSON action. Hosted credentials and live hosted endpoints were outside this verification.
