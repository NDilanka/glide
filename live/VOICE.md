# Voice Stop in the live lab

Voice Stop is optional. Complete the [live lab setup](README.md) and install the [voice dependencies and local Vosk model](../voice/SETUP.md) in the same Python environment as the panel. On Windows, launch `windows/Start-Live-Voice.cmd` after extracting the model in the runtime directory. On Linux, start the usual `python -m live.panel` command with `--speech-model /path/to/vosk-model-small-en-us-0.15`.

Select **Enable voice Stop**. When the indicator says **Listening locally**, say **Glide stop** or **Glide cancel** as a complete phrase during preview or replay. The lab shows **Stopped by voice** after cleanup. To turn off the microphone, clear the checkbox or close the lab. The optional **Stop on uncertain matches** setting increases false interruptions. Stop and Esc remain available. Speech recognition runs locally without saving recordings. Approve and replay still requires pressing **Approve and replay once** on a visible preview. Voice Stop cancels pending actions. An action that already reached the disposable app may finish.

Run the WAV check with the same panel interpreter and local assets. On Windows, add `--edge`. On Linux without a display, prefix the command with `xvfb-run -a`.

```sh
python -m live.check_voice_panel --planner-python /path/to/planner/python \
  --model /path/to/qwen.gguf --tessdata /path/to/tessdata \
  --speech-model /path/to/vosk-model-small-en-us-0.15
```

The check opens the real Tk panel and local browser. It substitutes a microphone-ready signal and sends bundled synthetic WAV files through Vosk without opening audio devices. It verifies that cancellation reaches the worker before the next browser delivery, speech cannot change the instruction or approve replay, and microphone controls govern the Stop target. File processing times exclude microphone capture and speech duration.
