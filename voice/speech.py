"""Local fixed-status speech with asynchronous playback and cancellation."""

import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

from .echo import SpeakerReference

STATUS_MESSAGES = {
    "ready": "Ready for an instruction.",
    "review": "Review the proposed actions.",
    "approved": "Working.",
    "finished": "The work is finished.",
    "stopped": "The run was interrupted.",
    "error": "Review the results in the window.",
    "conversation_check": (
        "Here is a quick summary of the sample project. The team has finished "
        "reviewing the design and is now checking the desktop interface. "
        "The next meeting will cover the schedule for next week and the "
        "remaining items on the project checklist."
    ),
    "audio_check": (
        "The audio check is running. Say the interruption phrase now. "
        "This announcement will keep playing while the test waits for your response. "
        "If the test hears you, this announcement will end early."
    ),
}

_WINDOWS_SPEECH = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    if ($env:GLIDE_SPEECH_WAV) {
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
            16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
            [System.Speech.AudioFormat.AudioChannel]::Mono)
        $speaker.SetOutputToWaveFile($env:GLIDE_SPEECH_WAV, $format)
    }
    $speaker.Speak($env:GLIDE_SPEECH_TEXT)
} finally {
    $speaker.Dispose()
}
"""


@dataclass(frozen=True)
class _SpokenText:
    text: str


def _command(status, path=None):
    text = status.text if isinstance(status, _SpokenText) else STATUS_MESSAGES[status]
    if sys.platform == "win32":
        executable = shutil.which("powershell.exe")
        if not executable:
            raise RuntimeError(
                "Windows PowerShell is required for local spoken status."
            )
        env = os.environ.copy()
        env["GLIDE_SPEECH_TEXT"] = text
        env["GLIDE_SPEECH_WAV"] = str(Path(path).resolve()) if path else ""
        return [
            executable,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_SPEECH,
        ], env
    if sys.platform.startswith("linux"):
        executable = shutil.which("espeak-ng") or shutil.which("espeak")
        if not executable:
            raise RuntimeError("Install eSpeak NG for spoken status on Linux.")
        output = ["-w", str(Path(path).resolve())] if path else []
        speech = ["--stdin"] if isinstance(status, _SpokenText) else [text]
        return [executable, "-v", "en-us", *output, *speech], None
    raise RuntimeError("Spoken status supports Windows and Linux.")


def _launch(status, path=None):
    command, env = _command(status, path)
    return subprocess.Popen(
        command,
        env=env,
        stdin=subprocess.PIPE
        if isinstance(status, _SpokenText) and sys.platform.startswith("linux")
        else subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _wait(process, data=None):
    with process:
        try:
            _, error = process.communicate(input=data, timeout=30 if data else 15)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.communicate()
            raise RuntimeError("The local speech engine timed out.") from exc
        if process.returncode:
            detail = error.decode(errors="replace").strip()
            raise RuntimeError(detail or "The local speech engine failed.")


def render_status(status, path):
    """Render a fixed reply to WAV without opening an audio output device."""
    _wait(_launch(status, path))


@dataclass
class _Playback:
    gain_db: float
    reference: SpeakerReference | None
    cancelled: threading.Event = field(default_factory=threading.Event)
    process: subprocess.Popen | None = None
    dac_window: tuple[float, float] | None = None
    duck_until: float = 0.0
    final_buffer: bool = False


def _pcm_for_device(path, sounddevice, gain_db):
    with wave.open(str(path), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise ValueError("Expected mono PCM from the speech engine.")
        source_rate = audio.getframerate()
        samples = array("h", audio.readframes(audio.getnframes()))
    if not samples:
        raise ValueError("The speech engine produced no audio.")
    if sys.byteorder == "big":
        samples.byteswap()
    if gain_db:
        gain = 10 ** (gain_db / 20)
        samples = array("h", (round(gain * sample) for sample in samples))

    device = sounddevice.query_devices(kind="output")
    default_rate = int(device["default_samplerate"])
    for rate, channels in ((source_rate, 1), (default_rate, 1), (default_rate, 2)):
        try:
            sounddevice.check_output_settings(
                samplerate=rate, channels=channels, dtype="int16"
            )
        except sounddevice.PortAudioError:
            continue
        break
    else:
        raise RuntimeError("The default speaker could not play the local voice.")

    if source_rate != rate:
        resampled = array("h")
        for output in range(len(samples) * rate // source_rate):
            index, remainder = divmod(output * source_rate, rate)
            end = samples[min(index + 1, len(samples) - 1)]
            resampled.append(
                (samples[index] * (rate - remainder) + end * remainder) // rate
            )
        samples = resampled
    if channels == 2:
        stereo = samples * 2
        stereo[0::2] = stereo[1::2] = samples
        samples = stereo
    return samples.tobytes(), rate, channels


def _play_pcm(path, playback):
    import sounddevice

    pcm, rate, channels = _pcm_for_device(path, sounddevice, playback.gain_db)
    # Precompute the quieter signal outside the real-time callback.
    # Only the actual bytes sent to the speaker enter the echo reference.
    quiet = None
    if playback.gain_db < 0:
        samples = array("h", pcm)
        quiet = array("h", (value >> 2 for value in samples)).tobytes()
    frame_bytes = channels * 2
    done = threading.Event()
    position = 0

    def output(data, frames, timing, _status):
        nonlocal position
        count = frames * frame_bytes
        if playback.cancelled.is_set():
            data[:] = bytes(count)
            raise sounddevice.CallbackAbort
        source = (
            quiet
            if quiet is not None and time.perf_counter() < playback.duck_until
            else pcm
        )
        chunk = source[position : position + count]
        data[:] = chunk.ljust(count, b"\0")
        position += len(chunk)
        if chunk:
            dac_time = time.perf_counter() + (
                timing.outputBufferDacTime - timing.currentTime
            )
            first = (
                playback.dac_window[0] if playback.dac_window is not None else dac_time
            )
            playback.final_buffer = position == len(pcm)
            playback.dac_window = first, dac_time + len(chunk) / (rate * frame_bytes)
            if playback.reference is not None:
                frame_at = first + (position - len(chunk)) / (rate * frame_bytes)
                playback.reference.append(chunk, rate, channels, frame_at)
        if position == len(pcm):
            raise sounddevice.CallbackStop

    if playback.cancelled.is_set():
        return
    with sounddevice.RawOutputStream(
        samplerate=rate,
        channels=channels,
        dtype="int16",
        callback=output,
        finished_callback=done.set,
    ) as stream:
        deadline = time.monotonic() + len(pcm) / (rate * frame_bytes) + 5
        while not done.wait(0.02):
            if playback.cancelled.is_set():
                stream.abort()
                break
            if time.monotonic() >= deadline or not stream.active:
                raise RuntimeError(
                    "The speaker stream ended before playback completed."
                )


class SpeechOutput:
    def __init__(self, events: queue.SimpleQueue, event_factory, reference=None):
        self._events = events
        self._event_factory = event_factory
        self._lock = threading.Lock()
        self._playback = None
        self._last_output_end = float("-inf")
        self._reference = reference

    def speak(self, status, *, consent=False, gain_db=0.0):
        if consent is not True:
            raise PermissionError("Enable spoken status before playing speech.")
        if isinstance(status, _SpokenText):
            if not 1 <= len(status.text.strip()) <= 4096 or "\0" in status.text:
                raise ValueError("Provide a spoken reply of up to 4096 characters.")
        elif status not in STATUS_MESSAGES:
            raise ValueError("Unknown spoken status.")
        with self._lock:
            self._cancel()
            playback = self._playback = _Playback(gain_db, self._reference)
        threading.Thread(
            target=self._play,
            args=(status, playback),
            name="glide-voice-output",
            daemon=True,
        ).start()

    def _play(self, status, playback):
        try:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "status.wav"
                with self._lock:
                    if playback.cancelled.is_set():
                        return
                    process = playback.process = _launch(status, path)
                data = (
                    status.text.encode("utf8")
                    if isinstance(status, _SpokenText)
                    and sys.platform.startswith("linux")
                    else None
                )
                _wait(process, data)
                if not playback.cancelled.is_set():
                    _play_pcm(path, playback)
        except Exception as exc:  # noqa: BLE001 - report native playback errors to the UI
            with self._lock:
                if self._playback is playback:
                    self._events.put(self._event_factory("speech_error", str(exc)))
        finally:
            with self._lock:
                if playback.dac_window is not None:
                    self._last_output_end = max(
                        self._last_output_end, playback.dac_window[1]
                    )
                if self._playback is playback:
                    self._playback = None

    def _cancel(self):
        playback = self._playback
        self._playback = None
        if playback is None:
            return None
        now = time.perf_counter()
        playback.cancelled.set()
        window = playback.dac_window
        if window is not None:
            self._last_output_end = max(self._last_output_end, window[1])
        if playback.process is not None and playback.process.poll() is None:
            playback.process.kill()
        if window is not None and window[0] <= now < window[1]:
            return window[0]
        return None

    def duck(self):
        """Temporarily lower the speaker. Never modify a job's stop flag."""
        with self._lock:
            current = self._playback
            if not current or current.gain_db >= 0 or current.dac_window is None:
                return False
            current.duck_until = time.perf_counter() + 0.8
            return True

    def interruptible(self, captured_at):
        """Identify the reply that was audible when this mic block began."""
        with self._lock:
            current = self._playback
            if current is None or current.gain_db >= 0 or current.dac_window is None:
                return None
            start, end = current.dac_window
            at = time.perf_counter() if captured_at is None else captured_at
            return current if start <= at < end else None

    def interrupt(self, expected):
        """Never transfer a detected onset to a replacement utterance."""
        with self._lock:
            if expected is None or self._playback is not expected:
                return False
            window = expected.dac_window
            # interruptible() already bound the captured sound to this reply.
            # A scheduler delay between output callbacks can put the worker a
            # few milliseconds past the last supplied sample. Allow one input
            # block of jitter only while more audio remains to be scheduled.
            slack = 0.0 if expected.final_buffer else 0.05
            if (
                window is None
                or not window[0] <= time.perf_counter() < window[1] + slack
            ):
                return False
            self._cancel()
            return True

    def blocks_claps(self, captured_at):
        # Late microphone blocks can arrive after a finished output was cleared.
        with self._lock:
            end = self._last_output_end
            if self._playback is not None and self._playback.dac_window is not None:
                end = max(end, self._playback.dac_window[1])
            return (
                time.perf_counter() if captured_at is None else captured_at
            ) <= end + 0.35

    def pending(self):
        with self._lock:
            return self._playback is not None

    def speak_text(self, text, *, consent=False, gain_db=0.0):
        if not isinstance(text, str):
            raise TypeError("Spoken replies must be text.")
        self.speak(_SpokenText(text), consent=consent, gain_db=gain_db)

    def playing(self):
        with self._lock:
            window = self._playback.dac_window if self._playback else None
            return window is not None and window[0] <= time.perf_counter() < window[1]

    def silence(self):
        with self._lock:
            return self._cancel()
