"""Stream local audio into a cancellable Glide session."""

import json
import math
import queue
import threading
import time
import wave
from array import array
from dataclasses import dataclass, replace
from pathlib import Path

from .echo import EchoSuppressor, SpeakerReference
from .speech import SpeechOutput

STOP_COMMAND = "glide stop"
PLAN_PREFIX = "glide plan "
STOP_WORD_CONFIDENCE = 0.80
# Competing phrases let the decoder reject similar speech instead of forcing Stop.
STOP_NEAR_MATCHES = (
    "flight stop",
    "glide stopped",
    "glide stops",
    "glide top",
    "light stop",
    "slide stop",
)
SIGNAL_DBFS = -48
SILENCE_DBFS = -90
FRAME_MS = 50


def _level_dbfs(data):
    samples = array("h", data)
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    return max(SILENCE_DBFS, round(20 * math.log10(max(1, rms) / 32768)))


class _StopCandidate:
    """Require the exact partial to persist through a brief pause."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.peak = SILENCE_DBFS
        self.quiet_ms = self.matching_ms = 0

    def observe(self, recognizer, level):
        self.peak = max(self.peak, level)
        self.quiet_ms = (
            self.quiet_ms + FRAME_MS if level <= max(SIGNAL_DBFS, self.peak - 18) else 0
        )
        text = json.loads(recognizer.PartialResult()).get("partial", "")
        self.matching_ms = self.matching_ms + FRAME_MS if text == STOP_COMMAND else 0
        return self.quiet_ms >= 300 and self.matching_ms >= 250


@dataclass(frozen=True)
class AudioDiagnostics:
    level_dbfs: int = SILENCE_DBFS
    peak_dbfs: int = SILENCE_DBFS
    signal_until: float = 0.0
    matched: bool | None = None

    @property
    def has_signal(self):
        return time.monotonic() < self.signal_until


@dataclass(frozen=True)
class VoiceEvent:
    kind: str
    text: str = ""
    target: threading.Event | None = None
    generation: int = 0
    speech_interrupted: bool = False
    speech_started_at: float | None = None
    partial_stop: bool = False


class VoiceSession:
    """Voice supplies a draft or sets an existing job's local stop flag."""

    def __init__(
        self,
        model_path=None,
        *,
        vocabulary="open",
        diagnostics=False,
        playback_gain_db=-16.0,
        echo_suppression=True,
    ):
        if not -36 <= playback_gain_db <= 0:
            raise ValueError("Listening playback gain must be between -36 and 0 dB.")
        self.model_path = Path(model_path).expanduser() if model_path else None
        self._playback_gain_db = playback_gain_db
        if vocabulary == "catalog":
            from language.planner import CATALOG

            self._catalog_drafts = frozenset(
                f"{action} {target}"
                for action, targets in CATALOG.items()
                for target in targets
            )
            draft_phrases = tuple(
                PLAN_PREFIX + draft for draft in sorted(self._catalog_drafts)
            )
            self._grammar = (STOP_COMMAND, *draft_phrases, *STOP_NEAR_MATCHES, "[unk]")
        elif vocabulary == "open":
            self._catalog_drafts = None
            self._grammar = None
        else:
            raise ValueError("Voice vocabulary must be open or catalog.")
        self._measure_audio = diagnostics
        self._diagnostics = AudioDiagnostics()
        self.events = queue.SimpleQueue()
        self._state = threading.Lock()
        self._generation = 0
        self._target = None
        self._capture = None
        self._capture_stop = None
        self._closed = False
        self._model = None
        self._echo_available = False
        self._filtered_frames = 0
        self._reference = SpeakerReference(enabled=False) if echo_suppression else None
        self._speech = SpeechOutput(self.events, VoiceEvent, self._reference)

    def is_current(self, event):
        with self._state:
            return not self._closed and event.generation == self._generation

    def arm(self, stop_event):
        with self._state:
            self._target = stop_event
            self._generation += 1
            self._diagnostics = replace(
                self._diagnostics, peak_dbfs=SILENCE_DBFS, matched=None
            )

    def disarm(self):
        self.arm(None)

    def diagnostics(self):
        with self._state:
            return self._diagnostics

    @property
    def echo_available(self):
        """Whether the last microphone startup enabled reference suppression."""
        with self._state:
            return self._echo_available

    @property
    def filtered_frames(self):
        """Number of microphone frames filtered since the last start."""
        with self._state:
            return self._filtered_frames

    def _measure(self, level):
        with self._state:
            previous = self._diagnostics
            self._diagnostics = replace(
                previous,
                level_dbfs=level,
                peak_dbfs=max(level, previous.peak_dbfs),
                signal_until=time.monotonic() + 0.35
                if level >= SIGNAL_DBFS
                else previous.signal_until,
            )

    def start(self, *, consent=False):
        if consent is not True:
            raise PermissionError("Enable the microphone before starting recognition.")
        with self._state:
            if self._closed or self._capture is not None:
                raise RuntimeError(
                    "The voice session is closed or its microphone is still active."
                )
            self._capture_stop = threading.Event()
            self._echo_available = False
            self._filtered_frames = 0
            self._capture = threading.Thread(
                target=self._listen,
                args=(self._capture_stop,),
                name="glide-voice-input",
                daemon=True,
            )
            self._capture.start()

    def speak(self, status, *, consent=False):
        with self._state:
            if self._closed:
                return
            listening = (
                self._capture_stop is not None and not self._capture_stop.is_set()
            )
            self._speech.speak(
                status,
                consent=consent,
                gain_db=self._playback_gain_db if listening else 0.0,
            )

    def playing(self):
        return self._speech.playing()

    def silence(self):
        self._speech.silence()

    def disable_input(self):
        """Revoke microphone consent and invalidate queued dictation."""
        with self._state:
            self._generation += 1
            if self._capture_stop is not None:
                self._capture_stop.set()
            if self._reference is not None:
                self._reference.enable(False)

    def close(self):
        with self._state:
            self._closed = True
            self._target = None
            self._generation += 1
            if self._capture_stop is not None:
                self._capture_stop.set()
            if self._reference is not None:
                self._reference.enable(False)
        self._speech.silence()

    def _recognizer(self, rate):
        if self.model_path is None or not self.model_path.is_dir():
            raise ValueError("Choose an extracted local Vosk speech model directory.")
        from vosk import KaldiRecognizer, Model, SetLogLevel

        if self._model is None:
            SetLogLevel(-1)
            model = Model(model_path=str(self.model_path.resolve()))
            if self._grammar:
                words = {word for phrase in self._grammar for word in phrase.split()}
                if not (self.model_path / "graph" / "Gr.fst").is_file() or any(
                    model.vosk_model_find_word(word) < 0 for word in words
                ):
                    raise ValueError(
                        "Catalog voice requires a grammar-capable US English Vosk model."
                    )
            self._model = model
        args = (json.dumps(self._grammar),) if self._grammar else ()
        recognizer = KaldiRecognizer(self._model, rate, *args)
        recognizer.SetWords(True)
        return recognizer

    def _accept(self, generation, result, stop_capture=None, *, partial=False):
        text = " ".join(result.get("text", "").split())
        with self._state:
            if (
                self._closed
                or generation != self._generation
                or (stop_capture is not None and stop_capture.is_set())
            ):
                return
            matched = False
            if self._target is not None:
                words = result.get("result", [])
                if (
                    text == STOP_COMMAND
                    and len(words) == 2
                    and all(word["conf"] >= STOP_WORD_CONFIDENCE for word in words)
                    and not self._target.is_set()
                ):
                    matched = True
                    self._target.set()
                    speech_started_at = self._speech.silence()
                    self.events.put(
                        VoiceEvent(
                            "stop",
                            target=self._target,
                            generation=generation,
                            speech_interrupted=speech_started_at is not None,
                            speech_started_at=speech_started_at,
                            partial_stop=partial,
                        )
                    )
            elif text.startswith(PLAN_PREFIX):
                draft = text[len(PLAN_PREFIX) :]
                if self._catalog_drafts is None or draft in self._catalog_drafts:
                    matched = True
                    self.events.put(
                        VoiceEvent("dictation", draft, generation=generation)
                    )
            if self._measure_audio and text:
                self._diagnostics = replace(self._diagnostics, matched=matched)

    def _consume(
        self, recognizer, candidate, generation, data, stop_capture=None, *, raw=None
    ):
        target = self._target
        watch_partial = self._grammar and target is not None and not target.is_set()
        level = (
            _level_dbfs(data) if self._measure_audio or watch_partial else SILENCE_DBFS
        )
        if self._measure_audio:
            self._measure(_level_dbfs(raw) if raw is not None else level)
        if recognizer.AcceptWaveform(data):
            candidate.reset()
            self._accept(generation, json.loads(recognizer.Result()), stop_capture)
        elif watch_partial and candidate.observe(recognizer, level):
            result = json.loads(recognizer.FinalResult())
            recognizer.Reset()
            candidate.reset()
            self._accept(generation, result, stop_capture, partial=True)

    def _listen(self, stop_capture):
        audio = queue.Queue(maxsize=16)
        discontinuity = threading.Event()
        try:
            import sounddevice

            rate = int(sounddevice.query_devices(kind="input")["default_samplerate"])
            recognizer = self._recognizer(rate)
            candidate = _StopCandidate()
            suppressor = None
            if self._reference is not None:
                try:
                    suppressor = EchoSuppressor(self._reference, rate)
                except ModuleNotFoundError as exc:
                    if exc.name != "numpy":
                        raise

            def capture(data, frames, timing, status):
                if status:
                    discontinuity.set()
                    return
                at = time.perf_counter()
                if timing is not None and timing.inputBufferAdcTime:
                    at += timing.inputBufferAdcTime - timing.currentTime
                else:
                    at -= frames / rate
                try:
                    audio.put_nowait((self._generation, bytes(data), at))
                except queue.Full:
                    discontinuity.set()

            if stop_capture.is_set():
                return
            with sounddevice.RawInputStream(
                samplerate=rate,
                blocksize=max(1, rate // 20),
                channels=1,
                dtype="int16",
                callback=capture,
            ) as stream:
                with self._state:
                    if stop_capture.is_set():
                        return
                    if suppressor is not None:
                        self._reference.enable(True)
                        self._echo_available = True
                    self.events.put(VoiceEvent("ready", generation=self._generation))
                segment = None
                while not stop_capture.is_set():
                    if not stream.active:
                        raise RuntimeError("The microphone stream ended.")
                    if discontinuity.is_set():
                        discontinuity.clear()
                        # Discard queued audio after a gap rather than joining separate words.
                        while True:
                            try:
                                audio.get_nowait()
                            except queue.Empty:
                                break
                        recognizer.Reset()
                        candidate.reset()
                        segment = None
                    try:
                        generation, data, at = audio.get(timeout=0.10)
                    except queue.Empty:
                        continue
                    if generation != self._generation:
                        continue
                    if segment != generation:
                        recognizer.Reset()
                        candidate.reset()
                        segment = generation
                    filtered = (
                        suppressor.filter(data, at) if suppressor is not None else data
                    )
                    if filtered is not data:
                        with self._state:
                            self._filtered_frames += 1
                    self._consume(
                        recognizer,
                        candidate,
                        generation,
                        filtered,
                        stop_capture,
                        raw=data if filtered is not data else None,
                    )
        except Exception as exc:  # noqa: BLE001 - report native audio and Vosk worker errors
            with self._state:
                if not stop_capture.is_set():
                    self.events.put(
                        VoiceEvent("error", str(exc), generation=self._generation)
                    )
        finally:
            with self._state:
                if self._reference is not None:
                    self._reference.enable(False)
                self._capture = None
                self._capture_stop = None

    def replay(self, path):
        """Apply a local WAV to the same recognizer and command gate as live input."""
        with self._state:
            if self._closed or self._capture is not None:
                raise RuntimeError(
                    "WAV replay requires a session with no active microphone."
                )
            generation = self._generation
        source = str(path) if isinstance(path, Path) else path
        with wave.open(source, "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError("Expected 16-bit mono PCM WAV audio.")
            rate = audio.getframerate()
            recognizer = self._recognizer(rate)
            candidate = _StopCandidate()
            while data := audio.readframes(max(1, rate // 20)):
                self._consume(recognizer, candidate, generation, data)
            self._accept(generation, json.loads(recognizer.FinalResult()))
