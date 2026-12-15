# Local voice preview

Enable the microphone in the panel to start listening. Say **Glide plan archive Atlas** while the panel is idle to enter a draft, then review and submit it with the existing controls. Say **Glide stop** or **Glide cancel** as a complete utterance to interrupt a job that's already running. The Stop button and Esc remain available. Enable spoken status separately to hear brief messages such as “Working.”

Live conversation offers [speech interruption and local follow-up questions](../duplex/SESSION.md#talking-over-a-reply). See the [transcription benchmark and correction workflow](../evidence/transcription/README.md). The [Windows and simulator evidence](../evidence/conversation/README.md) separates audible cutoff from transcription and task cancellation.

See [how Freefall separates playback from task cancellation](FREEFALL.md), [capture recovery](CAPTURE.md) and [the latest measurements](../evidence/field/README.md).

An optional [two-clap Stop](CLAP_STOP.md) can interrupt an armed job during a pause in Glide playback.

The microphone and spoken status default to off. The speech engine reads an explicitly configured local model directory. Audio is processed in memory without writing recordings or sending them to a service. Recognized requests go into the editable instruction field. Only the existing panel approval control can authorize a run. When a job starts or finishes, the voice session discards pending recognition from the previous state.

## Install the optional dependencies

Follow the [guided setup](SETUP.md) with the panel environment. It works with the unseeded Linux environment from language setup. The manual alternative below assumes pip is available.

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

### Hybrid dictation and Stop

With the hybrid vocabulary, enable the microphone and say **Glide plan create a document about the meeting** while idle. The complete, recognized “Glide plan” prefix opens an editable draft. Review the text in the panel and use its controls to proceed. While a job is armed, only the existing Stop gate can act. Say **Glide stop** or **Glide cancel**. Open-ended dictation resumes when the panel returns to idle.

Hosts select `VoiceSession(model_path, vocabulary="hybrid")`. The armed decoder uses the catalog grammar, near-match competitors and confidence checks. The change of decoder preserves the local Vosk model in memory. Arming, disarming, replacing a job, revoking capture or detecting a capture gap invalidates earlier recognition results. The capture callback drops a block whose samples straddle a transition. At each hybrid boundary the listener builds a fresh decoder before feeding the next valid block. Use `is_current(event)` before inserting a queued draft into the panel.

```sh
python -m voice.check_hybrid --model /path/to/vosk-model-small-en-us-0.15
```

The check uses WAV recordings and a synthetic microphone stream at 16 kHz and 44.1 kHz. It tests out-of-catalog dictation, armed Stop and Cancel, explicit microphone consent, a split utterance across a gap, queue overflow, and delayed decoder results crossing authority changes. It opens no audio devices. The document fixture uses the AWB synthetic voice. In a separate four-voice trial at 16 kHz, the unrestricted decoder misheard “Glide plan” as “flight plan” or “like plan” for three voices on this document phrase; those readings produce no draft. Physical microphone performance still requires attended testing.


## Verify an attended microphone and speaker

Run this on the machine with the devices you want to test, in a quiet setting.

```sh
python -m voice.attended --model /path/to/vosk-model-small-en-us-0.15 --gui --catalog
```

Select **Enable microphone and speaker** to begin. Speak the draft, choose **Start playback**, then say “Glide stop” when the green cue appears. The meter shows input level and whether a command matched. The check discards other recognized text and saves no recordings or transcripts. It runs a synthetic job without opening a desktop app or using a planner. Omit `--gui` to use an interactive terminal and type `YES` at the consent prompt.

Spoken status defaults to −16 dB gain while the microphone is enabled. Set `--playback-gain-db -20` to run the attended test with less playback volume. With NumPy installed, the microphone worker also compares each frame with a short in-memory reference from Glide's own speaker callback. It searches up to 240 ms of delay and subtracts only correlated playback, with support for up to two weaker reflections. It does not process other apps' playback. Without NumPy the local speech pipeline still works with gain reduction.

The reported times include the time taken to respond. The interruption passes when the task receives Stop during the speaker stream's estimated playback interval and cancels the remaining audio. That estimate uses PortAudio's device clock for the output frames. Audio is disabled after the check succeeds, fails, times out, or is cancelled. [PortAudio playback timestamps](https://python-sounddevice.readthedocs.io/en/latest/_modules/sounddevice.html)

## Compare echo suppression using synthetic audio

```sh
python -m voice.echo_check --model /path/to/vosk-model-small-en-us-0.15
python -m voice.echo_check --model /path/to/vosk-model-small-en-us-0.15 --stress
python -m unittest voice.test_echo
```

The comparison sends the same synthetic microphone signal through Vosk before and after filtering. The default run varies playback delay from 37 to 176 ms and gain from 0.42 to 0.93. The stress run changes the delays, gains, noise seeds and reflection timing, and increases noise. Both reuse the same two synthetic voices. The checks open no audio devices and write no recordings.

The filter first estimates the direct signal and a weaker reflection together. It can fit an additional reflection and short impulse responses when playback is clearly present. After two consistent high-confidence matches, it can hold the measured path for up to 800 ms while the user speaks. It checks alignment with playback before subtracting it. While listening, sustained input can also briefly reduce Glide’s own speaker level.

The [current development checks](../evidence/next/README.md) recovered 6 of 6 commands in both mixes on both hosts, with zero false Stops in 12 controls per mix. The [harder challenge](CHALLENGE.md) still has misses and a false Stop.

In the earlier Linux build the filter recovered [6 of 6 first attempts](../evidence/live/echo-linux.txt) in the development cases and [4 of 6](../evidence/live/echo-stress-linux.txt) under more noise. Each run had zero false Stops in 12 controls. Without filtering both runs missed all six attempts. Room acoustics, device timing and different speakers can change these results.

## Single-attempt protocol

Run `python -m voice.attempts --model PATH` for three manually started trials with playback-reference filtering. Enable the microphone and speaker, select **Start trial**, and say “Glide stop” once on green. Stay silent if it misses. A trial times out after seven seconds. The microphone remains enabled between trials until the check closes or times out. The check prints a JSON record after each trial with the result, filtered frame count and cue-to-receipt time for successes. A final summary distinguishes complete and timed-out runs. No audio or transcripts are stored. The count relies on the participant saying the phrase once per trial. Cue-to-receipt includes human reaction time.

The optional [second recognizer](SPOTTER.md) can confirm either phrase. Add `--spotter-model PATH` to the trial command and `--phrase cancel` to display the second cue. The trial logs categories and signal statistics. Use the requested phrase throughout. Either recognized command cancels the synthetic job.

**Stop on uncertain matches** is a separate catalog-mode option, off by default. Select it in either panel or pass `--sensitive-stop` to the trial. It cancels pending work on a complete two-word decode even when its confidence fails the usual checks. It cannot authorize work. A similar phrase can cause a false interruption. In one noisy Linux test this raised Cancel detections from 7/12 to 11/12 with the verifier installed, and false Stops from 0/48 to 6/48. See the [paired results](../evidence/next/README.md). A completed action cannot be undone by stopping.

Speech can miss an interruption. Keep a manual Stop control available.

Catalog and hybrid sessions can recheck a borderline Stop or Cancel after suppressing noise in a short in-memory copy of the utterance. The resulting event only interrupts an armed job. See the [paired playback results and Windows checks](../evidence/duplex/voice-results.md) for the measured improvement, remaining misses and attended trial instructions.

The separate [Pause on similar speech preference](PRECAUTION.md) can halt an armed job on a completed near-match utterance. In the two-voice synthetic holdout it recovered three additional interruptions and paused sixteen more controls.

The attended check also supports the optional stop phrase “red panda.” Select it with `--phrase red-panda --spotter-model PATH`. The check requires a complete utterance and a second recognition pass. [Codeword protocol and paired replay results](CODEWORD.md)
