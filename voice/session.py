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
STOP_PHRASES = (STOP_COMMAND, "glide cancel")
PLAN_PREFIX = "glide plan "
STOP_WORD_CONFIDENCE = 0.80
CONFIRMED_WORD_FLOOR = 0.55
CONFIRMED_ANCHOR = 0.90


def _borderline(words):
    """Only one word can be uncertain. Require a strong anchor for the other."""
    if len(words) != 2:
        return False
    low, high = sorted(word["conf"] for word in words)
    return (
        CONFIRMED_WORD_FLOOR <= low < STOP_WORD_CONFIDENCE and high >= CONFIRMED_ANCHOR
    )


# Competing phrases let the decoder reject similar speech instead of forcing Stop.
STOP_NEAR_MATCHES = (
    "flight stop",
    "glide stopped",
    "glide stops",
    "glide top",
    "light stop",
    "slide stop",
    "guide stop",
    "glide stock",
    "glide shop",
    "flight cancel",
    "light cancel",
    "slide cancel",
    "glide cancelled",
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

    def __init__(self, verifier=None):
        self.verifier = verifier
        self.reset()

    def reset(self):
        if self.verifier is not None:
            self.verifier.reset()
        self.last_partial = None
        self.peak = SILENCE_DBFS
        self.loud_ms = self.quiet_ms = self.matching_ms = 0

    def observe(self, recognizer, level):
        self.peak = max(self.peak, level)
        self.quiet_ms = (
            self.quiet_ms + FRAME_MS if level <= max(SIGNAL_DBFS, self.peak - 18) else 0
        )
        text = json.loads(recognizer.PartialResult()).get("partial", "")
        if text != self.last_partial:
            self.matching_ms = 0
        self.last_partial = text if text in STOP_PHRASES else None
        self.matching_ms = self.matching_ms + FRAME_MS if self.last_partial else 0
        return self.quiet_ms >= 300 and self.matching_ms >= 250


@dataclass(frozen=True)
class AudioDiagnostics:
    level_dbfs: int = SILENCE_DBFS
    peak_dbfs: int = SILENCE_DBFS
    signal_until: float = 0.0
    matched: bool | None = None
    frames: int = 0
    signal_frames: int = 0
    gaps: int = 0
    exact_partial: bool = False
    low_confidence: bool = False
    near_match: bool = False
    other_result: bool = False
    ducked: bool = False

    def outcome(self):
        """Summarize observations without storing a transcript or inferring cause."""
        if self.matched:
            return "accepted"
        if self.low_confidence:
            return "below_confidence"
        if self.exact_partial:
            return "unconfirmed_partial"
        if self.near_match:
            return "near_match"
        if self.other_result:
            return "other_result"
        if self.gaps:
            return "capture_gap"
        if not self.frames:
            return "no_frames"
        if not self.signal_frames:
            return "below_meter_floor"
        return "no_final_result"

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
    corroborated: bool = False
    precautionary: bool = False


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
        spotter_model=None,
        sensitive_stop=False,
    ):
        if not -36 <= playback_gain_db <= 0:
            raise ValueError("Listening playback gain must be between -36 and 0 dB.")
        self.model_path = Path(model_path).expanduser() if model_path else None
        self._playback_gain_db = playback_gain_db
        self._spotter_model = spotter_model
        self._spotter = None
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
            # Include confusable nouns as competing decodes. Give the command
            # the combined prior of the two added noun phrases plus its own.
            self._grammar = (
                STOP_COMMAND,
                STOP_COMMAND,
                *STOP_PHRASES,
                *draft_phrases,
                *STOP_NEAR_MATCHES,
                "[unk]",
            )
        elif vocabulary == "open":
            if spotter_model:
                raise ValueError(
                    "Keyword confirmation requires the catalog vocabulary."
                )
            self._catalog_drafts = None
            self._grammar = None
        else:
            raise ValueError("Voice vocabulary must be open or catalog.")
        if sensitive_stop and not self._grammar:
            raise ValueError("Sensitive Stop requires the catalog vocabulary.")
        self._sensitive_stop = sensitive_stop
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

    def set_sensitive_stop(self, enabled):
        """Change the stop-only preference without applying it to old audio."""
        with self._state:
            if enabled and not self._grammar:
                raise ValueError("Sensitive Stop requires the catalog vocabulary.")
            if self._sensitive_stop != enabled:
                self._sensitive_stop = enabled
                self._generation += 1
                self._diagnostics = AudioDiagnostics()

    def arm(self, stop_event):
        with self._state:
            self._target = stop_event
            self._generation += 1
            self._diagnostics = AudioDiagnostics()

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

    def _measure(self, generation, level, filtered, candidate):
        with self._state:
            if generation != self._generation:
                return
            previous = self._diagnostics
            self._diagnostics = replace(
                previous,
                level_dbfs=level,
                frames=previous.frames + 1,
                signal_frames=previous.signal_frames + int(filtered >= SIGNAL_DBFS),
                exact_partial=previous.exact_partial or candidate.matching_ms > 0,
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

    def _candidate(self, rate):
        if not self._spotter_model:
            return _StopCandidate()
        if self._spotter is None:
            from .spotter import StopSpotter

            self._spotter = StopSpotter(self._spotter_model)
        return _StopCandidate(self._spotter.stream(rate))

    def _accept(
        self, generation, result, stop_capture=None, *, partial=False, keyword=None
    ):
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
                exact = text in STOP_PHRASES and len(words) == 2
                primary = exact and all(
                    word["conf"] >= STOP_WORD_CONFIDENCE for word in words
                )
                # The optional spotter can confirm a borderline, complete
                # utterance. It cannot supply a missing word or act alone.
                confirmed = (
                    exact
                    and text == keyword
                    and self._spotter is not None
                    and _borderline(words)
                )
                # Optional, stop-only preference. A complete but uncertain
                # command revokes pending work without authorizing a retry.
                precautionary = (
                    self._sensitive_stop and exact and not (primary or confirmed)
                )
                if (
                    primary or confirmed or precautionary
                ) and not self._target.is_set():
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
                            corroborated=not primary and confirmed,
                            precautionary=precautionary,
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
                previous = self._diagnostics
                self._diagnostics = replace(
                    previous,
                    matched=previous.matched or matched,
                    low_confidence=previous.low_confidence
                    or (
                        text in STOP_PHRASES
                        and self._target is not None
                        and not matched
                        and not self._target.is_set()
                    ),
                    near_match=previous.near_match or text in STOP_NEAR_MATCHES,
                    other_result=previous.other_result
                    or text not in (*STOP_PHRASES, *STOP_NEAR_MATCHES),
                )

    def _consume(
        self, recognizer, candidate, generation, data, stop_capture=None, *, raw=None
    ):
        target = self._target
        watch_partial = self._grammar and target is not None and not target.is_set()
        level = (
            _level_dbfs(data) if self._measure_audio or watch_partial else SILENCE_DBFS
        )
        if self._measure_audio:
            self._measure(
                generation,
                _level_dbfs(raw) if raw is not None else level,
                level,
                candidate,
            )
        if watch_partial and stop_capture is not None:
            # Lower only our own active reply. This cannot stop or authorize work.
            candidate.loud_ms = candidate.loud_ms + FRAME_MS if level >= -40 else 0
            if candidate.loud_ms >= 100:
                with self._state:
                    requested = (
                        generation == self._generation
                        and not stop_capture.is_set()
                        and self._speech.duck()
                    )
                    if (
                        requested
                        and self._measure_audio
                        and not self._diagnostics.ducked
                    ):
                        self._diagnostics = replace(self._diagnostics, ducked=True)
        if watch_partial and candidate.verifier is not None:
            candidate.verifier.accept(data)
        endpoint = recognizer.AcceptWaveform(data)
        if not endpoint and not (
            watch_partial and candidate.observe(recognizer, level)
        ):
            return
        result = json.loads(
            recognizer.Result() if endpoint else recognizer.FinalResult()
        )
        if not endpoint:
            recognizer.Reset()
        words = result.get("result", [])
        keyword = None
        if (
            candidate.verifier is not None
            and result.get("text") in STOP_PHRASES
            and _borderline(words)
            and candidate.verifier.finish()
        ):
            keyword = candidate.verifier.phrase
        candidate.reset()
        self._accept(
            generation, result, stop_capture, partial=not endpoint, keyword=keyword
        )

    def _listen(self, stop_capture):
        audio = queue.Queue(maxsize=16)
        discontinuity = threading.Event()
        try:
            import sounddevice

            rate = int(sounddevice.query_devices(kind="input")["default_samplerate"])
            recognizer = self._recognizer(rate)
            candidate = self._candidate(rate)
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
                        if self._measure_audio:
                            with self._state:
                                self._diagnostics = replace(
                                    self._diagnostics, gaps=self._diagnostics.gaps + 1
                                )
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
            candidate = self._candidate(rate)
            while data := audio.readframes(max(1, rate // 20)):
                self._consume(recognizer, candidate, generation, data)
            self._accept(generation, json.loads(recognizer.FinalResult()))
