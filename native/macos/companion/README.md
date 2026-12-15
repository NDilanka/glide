# Glide Companion for macOS

Glide opens a workflow preview window from the macOS menu bar. Type a request and select **Preview** to see the steps as the local planner proposes them. When the entire preview is ready, select **Mark Reviewed** to record review in the current window. This window previews workflows and keeps review state in memory.

**Stop Preview** in the window or menu clears the steps and cancels any running request. Editing the request or closing the window also withdraws its preview. A completion already in transit cannot restore withdrawn steps.

## Build and launch

Use macOS 14.2 or later with Xcode Command Line Tools, Python 3.11 or later, a planner Python environment with `llama_cpp`, and the [pinned planner GGUF](../../../language/setup.sh). Supply absolute paths to both interpreters and the model. From the runtime directory, run these commands with your interpreter and model paths.

```sh
sh native/macos/companion/build.sh
native/macos/companion/.build/GlideCompanion.app/Contents/MacOS/GlideCompanion \
  "$PWD" /absolute/path/to/python3 /absolute/path/to/planner-env/bin/python \
  /absolute/path/to/qwen2.5-1.5b-instruct-q4_k_m.gguf
```

To enable **Open Window Reader**, build the [separate ScreenCaptureKit fixture](../README.md) and append the absolute path to its Python environment with Pillow. The button opens the fixture. macOS manages Screen Recording permission, and **Read once** requests a frame of the fixture window. The companion displays the returned swatch color. **Stop** in the fixture stops its reads. **Quit Glide** closes both local sessions.

## Checks

```sh
python3 -B -m unittest discover -s native/macos/companion -p test_plan.py -v
native/macos/companion/.build/GlideCompanion.app/Contents/MacOS/GlideCompanion --self-test
```

The Python check uses a simulated model worker with the real local protocol to verify streamed completion and cancellation after a step appears. The native self-test checks preview withdrawal, late events from an invalidated request, and the transition to reviewed. The [manual macOS workflow](../../../.github/workflows/macos-smoke.yml) builds the app and runs both checks. Verify menu bar behavior and Screen Recording permission in an attended Mac session.
