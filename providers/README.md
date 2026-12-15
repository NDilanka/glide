# Two-model CPU interchange check

Run the same Glide planner against Qwen2.5 Instruct 1.5B and 0.5B Q4_K_M on one local streaming Chat Completions endpoint. The harness selects the model by its request alias, switches back to the primary model for a final trial and closes the server on exit. Model inference and plan validation run locally. The endpoint binds an ephemeral port on `127.0.0.1` and requires no account or key.

## Windows reproduction

Start with the existing Windows language setup from the runtime root. It provides the pinned CPU wheel in `.glide-plan` and the 1.5B GGUF in `language\qwen.gguf`. Install the optional server dependencies, then download the second model once. These two setup steps need network access. [Windows setup](../windows/README.md)

```powershell
$python = ".\.glide-plan\Scripts\python.exe"
& $python -m pip install --only-binary=:all: "llama-cpp-python[server]==0.3.38"
$alternate = ".\language\qwen2.5-0.5b-instruct-q4_k_m.gguf"
curl.exe --fail --location --proto "=https" --proto-redir "=https" --continue-at - --output $alternate "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf"
```

Run the following command offline. It verifies both SHA-256 digests before loading weights. Standard output is JSON. A missed expected result gives exit code 1.

```powershell
& $python -I -B providers\check_interchange.py --primary .\language\qwen.gguf --alternate $alternate
```

On Linux, use the CPU planner interpreter with the same server extras.

```sh
python -I -B providers/check_interchange.py --primary /path/to/1.5b.gguf --alternate /path/to/0.5b.gguf
```

| Model | SHA-256 |
| --- | --- |
| Qwen2.5-1.5B-Instruct Q4_K_M | `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` |
| Qwen2.5-0.5B-Instruct Q4_K_M | `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db` |

Qwen publishes the 491,400,032-byte 0.5B GGUF and its digest under the Apache 2.0 model license. The checkout contains scripts and synthetic evidence. The weights are separate downloads. [Pinned GGUF and digest](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/blob/9217f5db79a29953eb74d5343926648285ec7e67/qwen2.5-0.5b-instruct-q4_k_m.gguf) · [Qwen model license](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/blob/main/LICENSE) · [Primary model notice](../THIRD_PARTY.md)

## What the check measures

Each model receives six positive requests and four refusal cases. Positive cases cover fixture catalog actions, a two-action sequence, document text and spreadsheet rows. Two refusal cases reach inference with an unknown or mismatched target. Negation and mixed unsafe requests must stop at planner preflight with zero model streams. Each proposed action passes Glide's existing typed validator.

The client is the production `OpenAIChatModel`; the endpoint is `llama_cpp.server` running CPU inference. The harness also requests structured JSON from each model and counts nonempty text deltas on each completed event stream. These counts measure streamed fragments. They do not measure tokenizer throughput. To catch alias fallback, the harness checks the loaded model's file identity against the verified weight path on every completed stream. That readback uses the server internals in the pinned llama-cpp-python 0.3.38.

The Linux run passed all 21 planner trials, including the final return to the 1.5B model. Both JSON probes returned the exact two requested fields. The 1.5B model emitted 16 nonempty text deltas and the 0.5B model emitted 12. The loaded GGUF metadata confirmed the requested model for all three phases. These results cover serial requests on the fixed fixture set. The [Windows run](../evidence/next/interchange-windows.json) also passed all 21 cases and both JSON probes. [Recorded results](interchange.json)
