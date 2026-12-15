# Local voice preview

Enable the microphone in the panel to start listening. Say **Glide plan archive Atlas** while the panel is idle to enter a draft, then review and submit it with the existing controls. Say **Glide stop** as a complete utterance to interrupt a job that's already running. The Stop button and Esc remain available. Enable spoken status separately to hear brief messages such as “Working.”

The microphone and spoken status default to off. The speech engine reads an explicitly configured local model directory. Audio is processed in memory without writing recordings or sending them to a service. Recognized requests go into the editable instruction field. Only the existing panel approval control can authorize a run. When a job starts or finishes, the voice session discards pending recognition from the previous state.

## Install the optional dependencies

Use the same Python environment that runs the panel.

```sh
python -m pip install -r voice/requirements.txt
```

On Debian and Ubuntu, install `libportaudio2` for microphone input and playback and `espeak-ng` for speech synthesis. On Windows x64, the `sounddevice` wheel includes PortAudio. Spoken status uses Windows PowerShell 5.1 and its installed desktop speech voices. The WAV-only recognition check works without PortAudio or physical audio devices.

Download and extract the [Vosk small US English model](https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip). The archive used for the checks has SHA-256 `30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498`. Pass the directory named `vosk-model-small-en-us-0.15` to the panel's voice model option. The base installer does not download these optional speech assets. On Windows, extract the model in the runtime root and open `windows/Start-Voice.cmd`. On Linux, add `--speech-model PATH --vocabulary catalog` to the usual panel command. Once installed, recognition and speech output run locally. [Vosk model catalog](https://alphacephei.com/vosk/models) · [PortAudio installation](https://python-sounddevice.readthedocs.io/en/latest/installation.html) · [Windows audio synthesis](https://learn.microsoft.com/en-us/dotnet/api/system.speech.synthesis.speechsynthesizer)

## Verify without a microphone or speakers

From the runtime directory, with `vosk` installed:

```sh
python -m voice.check --model /path/to/vosk-model-small-en-us-0.15
python -m voice.check --model /path/to/vosk-model-small-en-us-0.15 --render-status
python -m voice.check --model /path/to/vosk-model-small-en-us-0.15 --catalog --render-status
```

The check streams bundled synthetic WAV files through Vosk while a cooperative test job waits on the same kind of stop event used by the panel. It verifies that a standalone command cancels the armed job, including a fixture with “Working” mixed at 10% amplitude. Spoken approval, background conversation, and a longer utterance starting with “Glide stop” leave the job running. The optional output check renders each local status message to a temporary WAV and passes it back through recognition to check for false activation. The tests open neither capture nor output hardware. Regenerate the fixtures with `bash voice/fixtures/generate.sh` and an FFmpeg build with libflite.

The default mode uses finalized utterances. Catalog mode restricts the draft vocabulary to the planner's sample archive, pin, and download targets. Say “Glide plan” followed by the verb and target, then pause. Catalog mode can also recognize Stop from a stable partial when the phrase is followed by a brief pause and the recognizer confirms both words. The catalog check accepts Stop over a status sample mixed at 20% amplitude and rejects similar phrases mixed with a status sample at 25% amplitude. These are file mixes. Room noise or louder playback can mask a command, and a recording of the exact phrase can trigger Stop. WAV processing time is elapsed time for a file processed without realtime pacing.

## Verify an attended microphone and speaker

Run this on the machine with the devices you want to test, in a quiet setting.

```sh
python -m voice.attended --model /path/to/vosk-model-small-en-us-0.15 --gui --catalog
```

Select **Enable microphone and speaker** to begin. Speak the draft, choose **Start playback**, then say “Glide stop” when the green cue appears. The meter shows input level and whether a command matched. The check discards other recognized text and saves no recordings or transcripts. It runs a synthetic job without opening a desktop app or using a planner. Omit `--gui` to use an interactive terminal and type `YES` at the consent prompt.

Spoken status defaults to −16 dB gain while the microphone is enabled. Set `--playback-gain-db -20` to run the attended test with less playback volume. With NumPy installed, the microphone worker also compares each frame with a short in-memory reference from Glide's own speaker callback. It searches up to 240 ms of delay and subtracts only correlated playback, with support for one weaker reflection. It does not process other apps' playback. Without NumPy the local speech pipeline still works with gain reduction.

The reported times include the time taken to respond. The interruption passes when the task receives Stop during the speaker stream's estimated playback interval and cancels the remaining audio. That estimate uses PortAudio's device clock for the output frames. Audio is disabled after the check succeeds, fails, times out, or is cancelled. [PortAudio playback timestamps](https://python-sounddevice.readthedocs.io/en/latest/_modules/sounddevice.html)

## Compare echo suppression using synthetic audio

```sh
python -m voice.echo_check --model /path/to/vosk-model-small-en-us-0.15
```

The comparison sends each first attempt to Vosk twice, with the same audio before and after filtering. It varies echo delay from 37 to 176 ms, gain from 0.42 to 0.93, and adds a weaker reflection and background noise. The Linux run missed 6 of 6 Stop attempts without filtering and 3 of 6 with filtering. False Stops dropped from 3 of 12 to 0 of 12. All three false Stops came from a deliberately injected speaker-only copy of the command. The experiment opens no audio devices and writes no recordings. The result measures a simulated echo path and does not establish performance on room acoustics or physical devices.


## Single-attempt protocol

Run `python -m voice.attempts --model PATH` for three manually started trials with playback-reference filtering. Enable the microphone and speaker, select **Start trial**, and say “Glide stop” once on green. Stay silent if it misses. A trial times out after seven seconds. The microphone remains enabled between trials until the check closes or times out. The output records the result, filtered frame count and cue-to-receipt time. No audio or transcripts are stored. The count relies on the participant saying the phrase once per trial. Cue-to-receipt includes human reaction time.

Speech can miss an interruption. Keep a manual Stop control available.
