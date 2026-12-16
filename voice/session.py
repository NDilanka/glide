"""Stream local audio into a cancellable Glide session."""

import json
import math
import queue
import threading
import time
import wave
from array import array
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, replace
from pathlib import Path

from .echo import EchoSuppressor, SpeakerReference
from .followup import confident_utterance as _confident_utterance
from .followup_worker import FollowupWorker, ReviewSuggestion
from .speech import SpeechOutput

STOP_COMMAND = "glide stop"
STOP_PHRASES = (STOP_COMMAND, "glide cancel")
STOP_CODEWORD = "red panda"
CODEWORD_COMPETITORS = (
    "red pan",
    "red pandas",
    "red panel",
    "red paint",
    "bread panda",
    "the red panda",
    "do not say red panda",
    "they said red panda",
    "red panda bear",
    "red panda now",
    "red panda at the zoo",
)
PLAN_PREFIX = "glide plan "
ADDRESSED_PREFIX = "glide please "
REVISION_PREFIX = "glide change to "
DRAFT_VERBS = frozenset(
    [
        "archive",
        "pin",
        "download",
        "create",
        "write",
        "make",
        "add",
        "move",
        "find",
        "show",
        "open",
    ]
)
BLOCKED_WORDS = frozenset(
    [
        "not",
        "never",
        "no",
        "don't",
        "dont",
        "cannot",
        "can't",
        "cancel",
        "stop",
        "approve",
        "approval",
        "allow",
        "accept",
        "confirm",
        "execute",
        "run",
        "resume",
        "yes",
        "unless",
        "if",
        "or",
        "and",
        "but",
        "then",
        "instead",
        "without",
        "maybe",
        "perhaps",
        "said",
        "says",
        "saying",
        "quoted",
        "quote",
        "should",
        "would",
        "could",
    ]
)


def _addressed_draft(result, prefix, catalog):
    text = result.get("text", "")
    draft = text.removeprefix(prefix)
    words = draft.split()
    if (
        draft == text
        or not 2 <= len(words) <= 32
        or words[0] not in DRAFT_VERBS
        or (words[0] in {"archive", "pin", "download"} and draft not in catalog)
        or BLOCKED_WORDS.intersection(words)
        or any(word.endswith("n't") for word in words)
        or words[-1] in {"a", "an", "the", "to", "with", "and", "about", "into", "for"}
    ):
        return None
    return draft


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


def _rescorable(result):
    text = result.get("text")
    words = result.get("result", [])
    return (
        text in STOP_PHRASES
        and [word.get("word") for word in words] == text.split()
        and _borderline(words)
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

    def __init__(self, verifier=None, claps=None, revision=None, draft_verifier=None):
        # These belong to a capture generation, not a Stop decoder endpoint.
        self.reply = None
        self.activity = None
        self.preroll = deque(maxlen=10)
        self.followup = None
        self.commands_pending = None
        self.rescorer = None
        self.verifier = verifier
        self.claps = claps
        self.revision = revision
        self.draft_verifier = draft_verifier
        self.draft_ready = False
        self.draft_quiet_ms = 0
        self.reset()

    def reset(self):
        if self.rescorer is not None:
            self.rescorer.clear()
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
    near_match_halt: bool = False
    other_result: bool = False
    ducked: bool = False
    codeword_candidate: bool = False
    device_overflow_gaps: int = 0
    device_status_gaps: int = 0
    queue_full_gaps: int = 0
    max_queue_wait_ms: int = 0
    max_worker_ms: int = 0
    input_rate_hz: int = 0
    max_generation_setup_ms: int = 0
    max_echo_ms: int = 0
    max_commands_ms: int = 0
    max_conversation_ms: int = 0

    def outcome(self):
        """Summarize observations without storing a transcript or inferring cause."""
        if self.near_match_halt:
            return "precautionary_near_match"
        if self.matched:
            return "accepted"
        if self.codeword_candidate:
            return "unconfirmed_codeword"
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
    clap_stop: bool = False
    noise_confirmed: bool = False
    near_match_halt: bool = False
    codeword_open_confirmed: bool = False
    codeword_stop: bool = False
    latency_ms: int | None = None
    mic_epoch: int | None = None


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
        near_match_halt=False,
        codeword_stop=False,
        review_questions=False,
        question_model=None,
        prefer_16khz=False,
        cross_check=False,
        direct_questions=False,
    ):
        if not -36 <= playback_gain_db <= 0:
            raise ValueError("Listening playback gain must be between -36 and 0 dB.")
        self.model_path = Path(model_path).expanduser() if model_path else None
        if not isinstance(prefer_16khz, bool):
            raise TypeError("16 kHz capture preference must be a boolean.")
        self._prefer_16khz = prefer_16khz
        self._playback_gain_db = playback_gain_db
        self._spotter_model = spotter_model
        self._spotter = None
        if not isinstance(codeword_stop, bool):
            raise TypeError("Codeword Stop requires a boolean preference.")
        if codeword_stop and (
            vocabulary not in {"catalog", "hybrid"} or not spotter_model
        ):
            raise ValueError(
                "Codeword Stop requires a catalog or hybrid vocabulary and keyword model."
            )
        self._codeword_stop = codeword_stop
        self._hybrid = vocabulary == "hybrid"
        self._review_questions = review_questions is True and self._hybrid
        self._yield_on_voice = False
        self._followups = False
        self._followup_until = 0.0
        self._followup_worker = None
        self._question_probe = None
        self._question_audio = None
        if question_model and not self._review_questions:
            raise ValueError("A question model requires hybrid review questions.")
        self._question_model = question_model
        if type(cross_check) is not bool:
            raise TypeError("Cross-check needs a boolean preference.")
        if cross_check and not question_model:
            raise ValueError("Cross-check requires a question verifier model.")
        if type(direct_questions) is not bool:
            raise TypeError("Direct question mode needs a boolean preference.")
        if direct_questions and (cross_check or not question_model):
            raise ValueError(
                "Direct question mode requires a separate local model and cannot be combined with cross-check."
            )
        self._direct_questions = direct_questions
        self._cross_check = cross_check
        self._question_verifier = None
        self._hands_free = False
        self._hands_free_catalog = frozenset()
        if vocabulary in {"catalog", "hybrid"}:
            from language.planner import CATALOG

            catalog_drafts = frozenset(
                f"{action} {target}"
                for action, targets in CATALOG.items()
                for target in targets
            )
            draft_phrases = tuple(
                PLAN_PREFIX + draft for draft in sorted(catalog_drafts)
            )
            # Include confusable nouns as competing decodes. Give the command
            # the combined prior of the two added noun phrases plus its own.
            self._grammar = (
                STOP_COMMAND,
                STOP_COMMAND,
                *STOP_PHRASES,
                *draft_phrases,
                *STOP_NEAR_MATCHES,
                *((STOP_CODEWORD, *CODEWORD_COMPETITORS) if codeword_stop else ()),
                "[unk]",
            )
            self._catalog_drafts = None if self._hybrid else catalog_drafts
            self._hands_free_catalog = catalog_drafts
        elif vocabulary == "open":
            if spotter_model:
                raise ValueError(
                    "Keyword confirmation requires the catalog or hybrid vocabulary."
                )
            self._catalog_drafts = None
            self._grammar = None
        else:
            raise ValueError("Voice vocabulary must be open, catalog or hybrid.")
        if sensitive_stop and not self._grammar:
            raise ValueError(
                "Sensitive Stop requires the catalog or hybrid vocabulary."
            )
        self._validate_near_match_halt(near_match_halt)
        self._near_match_halt = near_match_halt
        self._sensitive_stop = sensitive_stop
        self._clap_stop = False
        self._measure_audio = diagnostics
        self._reset_diagnostics()
        self.events = queue.SimpleQueue()
        self._state = threading.Lock()
        self._generation = 0
        self._audio_since = time.perf_counter()
        self._target = None
        self._capture = None
        self._capture_stop = None
        self._closed = False
        self._model = None
        self._echo_available = False
        self._filtered_frames = 0
        self._reference = SpeakerReference(enabled=False) if echo_suppression else None
        self._speech = SpeechOutput(self.events, VoiceEvent, self._reference)

    def _reset_diagnostics(self):
        self._diagnostics = AudioDiagnostics()
        self._diagnostic_window = object()

    def _boundary(self):
        # Called under _state. A callback delivered after this instant can contain
        # samples acquired before it. Reject the entire crossing block.
        self._followup_until = 0.0
        self._question_audio = None
        if self._followup_worker is not None:
            self._followup_worker.cancel()
        self._generation += 1
        self._audio_since = time.perf_counter()

    def is_current(self, event):
        with self._state:
            return not self._closed and event.generation == self._generation

    def set_sensitive_stop(self, enabled):
        """Change the stop-only preference without applying it to old audio."""
        with self._state:
            if enabled and not self._grammar:
                raise ValueError(
                    "Sensitive Stop requires the catalog or hybrid vocabulary."
                )
            if self._sensitive_stop != enabled:
                self._sensitive_stop = enabled
                self._boundary()
                self._reset_diagnostics()

    def _validate_near_match_halt(self, enabled):
        if not isinstance(enabled, bool):
            raise TypeError("Near-match halt needs a boolean preference.")
        if enabled and not self._grammar:
            raise ValueError(
                "Near-match halt requires the catalog or hybrid vocabulary."
            )

    def set_near_match_halt(self, enabled):
        """Opt in to stopping an armed job on a complete confusable phrase."""
        self._validate_near_match_halt(enabled)
        with self._state:
            if self._near_match_halt != enabled:
                self._near_match_halt = enabled
                self._boundary()
                self._reset_diagnostics()

    def set_hands_free(self, enabled):
        """Allow catalog drafts while idle and addressed replacement drafts while armed."""
        if not isinstance(enabled, bool):
            raise TypeError("Hands-free needs a boolean preference.")
        if enabled and not self._hybrid:
            raise ValueError("Hands-free needs the hybrid voice vocabulary.")
        with self._state:
            if self._hands_free != enabled:
                self._hands_free = enabled
                self._boundary()
                self._reset_diagnostics()

    def set_clap_stop(self, enabled):
        """Allow a pair of local clap-like impacts to interrupt an armed job."""
        if not isinstance(enabled, bool):
            raise TypeError("Clap Stop needs a boolean preference.")
        with self._state:
            if self._clap_stop != enabled:
                self._clap_stop = enabled
                self._boundary()
                self._reset_diagnostics()

    def arm(self, stop_event, *, question_probe=None, question_audio=None):
        if question_probe is not None and not (
            self._measure_audio and self._review_questions
        ):
            raise ValueError("Scoring requires a diagnostic question session.")
        if question_audio is not None and not (
            self._direct_questions
            and question_probe is not None
            and callable(question_audio)
            and stop_event is not None
        ):
            raise ValueError("Audio comparisons require a scored direct question.")
        with self._state:
            self._question_probe = question_probe
            self._target = stop_event
            self._boundary()
            self._question_audio = question_audio
            self._reset_diagnostics()

    def disarm_finished(self, target):
        """Return to idle unless a microphone stop/revision won the race."""
        with self._state:
            if target is self._target and target is not None and not target.is_set():
                if time.monotonic() < self._followup_until:
                    return False
                self._target = self._question_probe = None
                self._boundary()
                self._reset_diagnostics()

        return True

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

    def start(self, *, consent=False, mic_epoch=None):
        if consent is not True:
            raise PermissionError("Enable the microphone before starting recognition.")
        with self._state:
            if self._closed or self._capture is not None:
                raise RuntimeError(
                    "The voice session is closed or its microphone is still active."
                )
            self._boundary()
            self._capture_stop = threading.Event()
            self._echo_available = False
            self._filtered_frames = 0
            self._capture = threading.Thread(
                target=self._listen,
                args=(self._capture_stop, mic_epoch),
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
            if self._followup_until:
                self._boundary()

    def set_yield_on_voice(self, enabled, *, followups=False):
        """Silence active replies. Decoding a question needs a separate opt-in."""
        if type(enabled) is not bool or type(followups) is not bool:
            raise TypeError("Expected boolean playback preferences.")
        if followups and not (enabled and self._review_questions):
            raise ValueError("Only live review supports conversational follow-ups.")
        with self._state:
            if (enabled, followups) != (self._yield_on_voice, self._followups):
                self._yield_on_voice, self._followups = enabled, followups
                self._boundary()

    def _conversation(self, candidate, generation, target, capture, data, raw, at):
        """Observe only the active local reply. Keep recognition off the audio callback."""
        rate = (len(data) // 2) * (1000 // FRAME_MS)
        if candidate.followup is not None:
            self._advance_followup(candidate, generation, target, capture, data)
            return
        reply = self._speech.interruptible(at)
        if reply is not candidate.reply:
            candidate.reply = reply
            candidate.activity = None
            candidate.preroll.clear()
        if reply is None:
            return
        if candidate.activity is None:
            from .activity import SpeechActivity

            candidate.activity = SpeechActivity()
        if self._followups:
            candidate.preroll.append(data)
        if not candidate.activity.feed(data, rate, raw=raw):
            return
        with self._state:
            if (
                generation != self._generation
                or capture.is_set()
                or target is not self._target
                or target.is_set()
                or not self._speech.interrupt(reply)
            ):
                return
            if not self._followups:
                return
            # Keep this exact turn armed while the question worker finishes.
            self._followup_until = time.monotonic() + 9
            delay = candidate.activity.onset_ms
            if at is not None:
                delay += max(0, round((time.perf_counter() - at) * 1000) - FRAME_MS)
            self.events.put(
                VoiceEvent(
                    "yield",
                    target=target,
                    generation=generation,
                    speech_interrupted=True,
                    latency_ms=delay,
                )
            )
            previous = self._followup_worker
            if previous is not None and previous.thread.is_alive():
                # A revoked native call may still be unwinding. Do not stack decoders.
                self.events.put(
                    VoiceEvent("unheard", target=target, generation=generation)
                )
            else:
                self._followup_worker = candidate.followup = FollowupWorker(
                    self._model,
                    rate,
                    candidate.preroll,
                    self._followup_until,
                    self._question_verifier,
                    self._question_probe,
                    **(
                        {"question_audio": self._question_audio}
                        if self._question_audio is not None
                        else {}
                    ),
                    **({"cross_check": True} if self._cross_check else {}),
                    **({"direct_questions": True} if self._direct_questions else {}),
                )
            candidate.preroll.clear()
            candidate.reply = None

    def _advance_followup(self, candidate, generation, target, capture, block=None):
        with self._state:
            worker = candidate.followup
            if worker is None:
                return
            if (
                worker is not self._followup_worker
                or generation != self._generation
                or capture.is_set()
                or target is not self._target
                or target is None
                or target.is_set()
                or not self._followups
            ):
                worker.cancel()
                candidate.followup = None
                return
            finished, text = worker.advance(block)
            if finished:
                # A Stop may already be in the microphone queue behind the
                # frame whose native decode stalled. Finish those commands
                # before releasing the read-only result. advance() drops the
                # result at its deadline even if the consumer never catches up.
                if candidate.commands_pending and candidate.commands_pending():
                    if time.monotonic() < self._followup_until:
                        return
                    text = None
                worker.cancel()
                candidate.followup = None
                suggestion = isinstance(text, ReviewSuggestion)
                self.events.put(
                    VoiceEvent(
                        "followup" if text and not suggestion else "unheard",
                        text=text.text if suggestion else text or "",
                        target=target,
                        generation=generation,
                    )
                )

    def speak_text(self, text, *, consent=False, target=None):
        """Speak a local response while its optional job still owns the microphone."""
        with self._state:
            if self._closed or (
                target is not None and (target is not self._target or target.is_set())
            ):
                return
            listening = (
                self._capture_stop is not None and not self._capture_stop.is_set()
            )
            self._speech.speak_text(
                text,
                consent=consent,
                gain_db=self._playback_gain_db if listening else 0.0,
            )
            if self._followup_until:
                self._boundary()

    @property
    def question_comparison_model(self):
        """Reuse the validated local model for the opt-in scored check only."""
        if not (self._measure_audio and self._direct_questions):
            return None
        return self._question_verifier

    @property
    def question_model_id(self):
        """Report only the identity of a validated local question model."""
        return getattr(self._question_verifier, "model_id", "other")

    def playback_pending(self):
        return self._speech.pending()

    def playing(self):
        return self._speech.playing()

    def silence(self):
        self._speech.silence()

    def dismiss_followup(self):
        """Discard an unfinished question when the user takes back the floor."""
        with self._state:
            if self._followup_until:
                self._boundary()

    def disable_input(self):
        """Revoke microphone consent and invalidate queued dictation."""
        with self._state:
            self._boundary()
            if self._capture_stop is not None:
                self._capture_stop.set()
            if self._reference is not None:
                self._reference.enable(False)

    def wait_for_input_stop(self, timeout):
        """Wait outside the session lock for a revoked device to finish closing."""
        with self._state:
            capture = self._capture
            if capture is None:
                return True
            if not self._capture_stop.is_set():
                return False
        capture.join(timeout)
        return not capture.is_alive()

    def close(self):
        with self._state:
            self._closed = True
            self._target = self._question_probe = None
            self._boundary()
            if self._capture_stop is not None:
                self._capture_stop.set()
            if self._reference is not None:
                self._reference.enable(False)
        self._speech.silence()

    def _recognizer(self, rate, *, armed=None):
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
                        "The Stop grammar requires a grammar-capable US English Vosk model."
                    )
            self._model = model
        if armed is None:
            with self._state:
                armed = self._target is not None
        grammar = self._grammar if armed or not self._hybrid else None
        args = (json.dumps(grammar),) if grammar else ()
        recognizer = KaldiRecognizer(self._model, rate, *args)
        recognizer.SetWords(True)
        return recognizer

    def _prepare_spotter(self):
        if self._spotter_model and self._spotter is None:
            from .spotter import StopSpotter

            self._spotter = StopSpotter(
                self._spotter_model, codeword=self._codeword_stop
            )

    def _candidate(self, rate, *, armed=True, revision=None, defer_revision=False):
        claps = verifier = None
        if self._clap_stop and armed:
            from .claps import ClapPair

            claps = ClapPair(rate)
        if self._spotter_model and (armed or not self._hybrid):
            self._prepare_spotter()
            verifier = self._spotter.stream(rate)
        if self._hands_free and armed and revision is None and not defer_revision:
            revision = self._recognizer(rate, armed=False)
        draft_verifier = None
        if self._hands_free:
            from .draft_verifier import DraftVerifier

            prefixes = (
                (REVISION_PREFIX,)
                if armed
                else ("", "please ", PLAN_PREFIX, ADDRESSED_PREFIX)
            )
            phrases = frozenset(
                prefix + draft
                for prefix in prefixes
                for draft in self._hands_free_catalog
            )
            draft_verifier = DraftVerifier(self._model, rate, phrases)
        candidate = _StopCandidate(verifier, claps, revision, draft_verifier)
        if armed and self._grammar:
            from .stop_rescore import StopRescorer

            candidate.rescorer = StopRescorer(self._model, rate, self._grammar)
        return candidate

    def _stop_locked(self, generation, *, kind="stop", text="", **evidence):
        self._target.set()
        if self._followup_worker is not None:
            self._followup_worker.cancel()
        speech_started_at = self._speech.silence()
        self.events.put(
            VoiceEvent(
                kind,
                text=text,
                target=self._target,
                generation=generation,
                speech_interrupted=speech_started_at is not None,
                speech_started_at=speech_started_at,
                **evidence,
            )
        )

    def _accept_revision(self, generation, result, stop_capture):
        draft = _addressed_draft(result, REVISION_PREFIX, self._hands_free_catalog)
        if not draft or not (
            _confident_utterance(result) or result.get("catalog_agreement")
        ):
            return
        with self._state:
            if (
                self._hands_free
                and not self._closed
                and generation == self._generation
                and self._target is not None
                and not self._target.is_set()
                and (stop_capture is None or not stop_capture.is_set())
            ):
                self._stop_locked(generation, kind="revision", text=draft)

    def _accept(
        self,
        generation,
        result,
        stop_capture=None,
        *,
        partial=False,
        keyword=None,
        noise_confirmed=False,
        codeword_open_confirmed=False,
        endpoint=True,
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
            near_halt = False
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
                rescored = noise_confirmed and _rescorable(result)
                # Optional, stop-only preference. A complete but uncertain
                # command revokes pending work without authorizing a retry.
                precautionary = (
                    self._sensitive_stop
                    and exact
                    and not (primary or confirmed or rescored)
                )
                near_halt = (
                    self._near_match_halt
                    and endpoint
                    and not partial
                    and text in STOP_NEAR_MATCHES
                    and [word.get("word") for word in words] == text.split()
                    and all(word.get("conf", 0) >= 0.50 for word in words)
                    and not self._target.is_set()
                )
                codeword = (
                    self._codeword_stop
                    and endpoint
                    and not partial
                    and text == STOP_CODEWORD
                    and [w.get("word") for w in words] == STOP_CODEWORD.split()
                    and (
                        (
                            all(w.get("conf", 0) >= STOP_WORD_CONFIDENCE for w in words)
                            and (keyword == STOP_CODEWORD or codeword_open_confirmed)
                        )
                        or (keyword == STOP_CODEWORD and _borderline(words))
                    )
                )
                if codeword and not self._target.is_set():
                    matched = True
                    self._stop_locked(
                        generation,
                        codeword_stop=True,
                        corroborated=keyword == STOP_CODEWORD,
                        codeword_open_confirmed=codeword_open_confirmed,
                    )
                elif near_halt:
                    self._stop_locked(
                        generation, precautionary=True, near_match_halt=True
                    )
                elif (
                    primary or confirmed or rescored or precautionary
                ) and not self._target.is_set():
                    matched = True
                    self._stop_locked(
                        generation,
                        partial_stop=partial,
                        corroborated=not primary and confirmed,
                        precautionary=precautionary,
                        noise_confirmed=rescored and not confirmed,
                    )
            else:
                draft = None
                if self._hands_free:
                    if (
                        endpoint
                        and not partial
                        and (
                            _confident_utterance(result)
                            or result.get("catalog_agreement")
                        )
                    ):
                        command = text.removeprefix("please ")
                        if (
                            self._review_questions
                            and text.startswith(
                                (
                                    "glide what ",
                                    "glide where ",
                                    "glide which ",
                                    "glide how ",
                                    "glide why ",
                                    "glide when ",
                                    "glide who ",
                                )
                            )
                            and 4 <= len(text.split()) <= 48
                            and len(text) <= 640
                            and _confident_utterance(result)
                        ):
                            draft = text.removeprefix("glide ")
                        elif command in self._hands_free_catalog:
                            draft = command
                        else:
                            draft = _addressed_draft(
                                result, ADDRESSED_PREFIX, self._hands_free_catalog
                            ) or _addressed_draft(
                                result, PLAN_PREFIX, self._hands_free_catalog
                            )
                elif text.startswith(PLAN_PREFIX):
                    requested = text[len(PLAN_PREFIX) :]
                    if (
                        self._catalog_drafts is None
                        or requested in self._catalog_drafts
                    ):
                        draft = requested
                if draft:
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
                    near_match_halt=previous.near_match_halt or near_halt,
                    codeword_candidate=previous.codeword_candidate
                    or (self._codeword_stop and text == STOP_CODEWORD),
                    other_result=previous.other_result
                    or text not in (*STOP_PHRASES, *STOP_NEAR_MATCHES),
                )

    def _consume(
        self,
        recognizer,
        candidate,
        generation,
        data,
        stop_capture=None,
        *,
        raw=None,
        captured_at=None,
    ):
        target = self._target
        self._consume_commands(
            recognizer,
            candidate,
            generation,
            data,
            stop_capture,
            raw=raw,
            captured_at=captured_at,
        )
        commands_finished = time.perf_counter() if self._measure_audio else None
        # Give explicit Stop on this frame priority over any ready follow-up.
        if (
            self._grammar
            and self._yield_on_voice
            and stop_capture is not None
            and target is not None
            and (candidate.followup is not None or not target.is_set())
        ):
            self._conversation(
                candidate, generation, target, stop_capture, data, raw, captured_at
            )
        return commands_finished

    def _consume_commands(
        self, recognizer, candidate, generation, data, stop_capture, *, raw, captured_at
    ):
        target = self._target
        if candidate.claps is not None and target is not None and not target.is_set():
            if self._speech.blocks_claps(captured_at):
                candidate.claps.reset()
            elif candidate.claps.accept(data, captured_at):
                with self._state:
                    if (
                        self._clap_stop
                        and not self._closed
                        and generation == self._generation
                        and target is self._target
                        and not target.is_set()
                        and (stop_capture is None or not stop_capture.is_set())
                        and not self._speech.blocks_claps(captured_at)
                    ):
                        self._stop_locked(generation, clap_stop=True)
                        if self._measure_audio:
                            self._diagnostics = replace(self._diagnostics, matched=True)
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
        # Rearm the optional draft decoder only after continuous quiet. A
        # discontinuity could otherwise turn "do not [gap] archive atlas" into a draft.
        if self._hands_free:
            blocked = candidate.followup is not None or self._speech.blocks_claps(
                captured_at
            )
            draft_decoder = candidate.revision if target is not None else recognizer
            if blocked and candidate.draft_ready and draft_decoder is not None:
                draft_decoder.Reset()
            if blocked:
                if candidate.draft_verifier:
                    candidate.draft_verifier.clear()
                candidate.draft_ready = False
                candidate.draft_quiet_ms = 0
            elif not candidate.draft_ready:
                quiet = _level_dbfs(data) <= -45
                candidate.draft_quiet_ms = (
                    candidate.draft_quiet_ms + FRAME_MS if quiet else 0
                )
                candidate.draft_ready = candidate.draft_quiet_ms >= 350
            if (
                candidate.draft_ready
                and candidate.draft_verifier
                and (target is None or not target.is_set())
            ):
                verifier = candidate.draft_verifier
                verifier.feed(data, verifier.leading and _level_dbfs(data) <= -55)
            if target is None and not candidate.draft_ready:
                return
            if (
                target is not None
                and candidate.revision
                and candidate.draft_ready
                and not target.is_set()
                and candidate.revision.AcceptWaveform(data)
            ):
                result = json.loads(candidate.revision.Result())
                if candidate.draft_verifier:
                    result["catalog_agreement"] = candidate.draft_verifier.finish(
                        result, _confident_utterance(result)
                    )
                self._accept_revision(generation, result, stop_capture)
        if watch_partial and stop_capture is not None and not self._yield_on_voice:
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
        if watch_partial and candidate.rescorer is not None:
            candidate.rescorer.feed(data, level)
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
        if endpoint and target is None and candidate.draft_verifier:
            result["catalog_agreement"] = candidate.draft_verifier.finish(
                result, _confident_utterance(result)
            )
        if not endpoint:
            recognizer.Reset()
        words = result.get("result", [])
        keyword = None
        if (
            candidate.verifier is not None
            and (
                (result.get("text") in STOP_PHRASES and _borderline(words))
                or (
                    self._codeword_stop
                    and endpoint
                    and result.get("text") == STOP_CODEWORD
                )
            )
            and candidate.verifier.finish()
        ):
            keyword = candidate.verifier.phrase
        noise_confirmed = (
            watch_partial
            and candidate.rescorer is not None
            and keyword is None
            and _rescorable(result)
            and candidate.rescorer.confirms(result["text"])
        )
        codeword_open_confirmed = (
            self._codeword_stop
            and watch_partial
            and endpoint
            and result.get("text") == STOP_CODEWORD
            and keyword != STOP_CODEWORD
            and [w.get("word") for w in words] == STOP_CODEWORD.split()
            and all(w.get("conf", 0) >= STOP_WORD_CONFIDENCE for w in words)
            and candidate.rescorer is not None
            and candidate.rescorer.open_confirms(STOP_CODEWORD)
        )
        candidate.reset()
        self._accept(
            generation,
            result,
            stop_capture,
            partial=not endpoint,
            keyword=keyword,
            noise_confirmed=bool(noise_confirmed),
            codeword_open_confirmed=bool(codeword_open_confirmed),
        )

    def _input_rate(self, device):
        native = int(device.query_devices(kind="input")["default_samplerate"])
        if self._prefer_16khz and native != 16000:
            try:
                device.check_input_settings(channels=1, dtype="int16", samplerate=16000)
            except device.PortAudioError:
                return native
            return 16000
        return native

    def _prepare_decoder(self, rate):
        # One outstanding spare per capture. A native decoder can stall while
        # initializing. Keep its work independent of the input stream and
        # avoid blocking interpreter shutdown on a thread-pool exit hook.
        spare = Future()

        def prepare():
            try:
                spare.set_result(self._recognizer(rate, armed=False))
            except Exception as exc:  # noqa: BLE001 - deliver native model errors to capture
                spare.set_exception(exc)

        threading.Thread(target=prepare, name="glide-decoder-prep", daemon=True).start()
        return spare

    def _listen(self, stop_capture, mic_epoch=None):
        # 800 ms normally. During a direct question, absorb up to 1.4 s of
        # contiguous input while the native command recognizer is stalled.
        normal_limit = 16
        audio = queue.Queue(maxsize=28 if self._direct_questions else normal_limit)
        queued_generation = None
        spare = None
        deferred_revision = False
        try:
            import sounddevice

            rate = self._input_rate(sounddevice)
            # A cold keyword engine can take longer than the 800 ms queue.
            # Prepare it before microphone capture even for an initially idle
            # hybrid session. Per-turn streams still start with empty state.
            self._prepare_spotter()
            if self._question_model and self._question_verifier is None:
                from .question_verifier import (
                    QuestionVerifier,
                    direct_question_verifier,
                )

                load = (
                    direct_question_verifier
                    if self._direct_questions
                    else QuestionVerifier
                )
                self._question_verifier = load(self._question_model)
            with self._state:
                segment = self._generation
                armed = self._target is not None
            recognizer = self._recognizer(rate, armed=armed)
            candidate = self._candidate(rate, armed=armed)
            if self._hybrid and self._hands_free:
                # The open-vocabulary graph can take longer than a capture frame
                # to initialize. Keep one unused decoder ready for the next turn.
                spare = Future()
                spare.set_result(self._recognizer(rate, armed=False))
            suppressor = None
            if self._reference is not None:
                try:
                    suppressor = EchoSuppressor(self._reference, rate)
                except ModuleNotFoundError as exc:
                    if exc.name != "numpy":
                        raise

            def clear_pending():
                for _ in range(audio.maxsize):
                    try:
                        audio.get_nowait()
                    except queue.Empty:
                        break

            def gap(cause):
                # The callback holds _state. Revoke in-flight results before
                # making room for the first block strictly after this gap.
                self._boundary()
                if self._measure_audio:
                    previous = self._diagnostics
                    self._diagnostics = replace(
                        previous,
                        gaps=previous.gaps + 1,
                        input_rate_hz=rate,
                        **{cause: getattr(previous, cause) + 1},
                    )
                clear_pending()

            def capture(data, frames, timing, status):
                nonlocal queued_generation
                now = time.perf_counter()
                at = now - frames / rate
                if timing is not None and timing.inputBufferAdcTime:
                    at = min(at, now + timing.inputBufferAdcTime - timing.currentTime)
                with self._state:
                    if stop_capture.is_set():
                        return
                    if status:
                        gap(
                            "device_overflow_gaps"
                            if getattr(status, "input_overflow", False)
                            else "device_status_gaps"
                        )
                        return
                    if at < self._audio_since:
                        return
                    generation = self._generation
                    if generation != queued_generation:
                        clear_pending()
                        queued_generation = generation
                    # Only the active read-only interruption gets burst space.
                    # Its candidate keeps revisions blocked during catch-up.
                    limit = normal_limit
                    if (
                        self._direct_questions
                        and self._followups
                        and candidate.followup is not None
                        and self._target is not None
                        and not self._target.is_set()
                        and time.monotonic() < self._followup_until
                    ):
                        limit = audio.maxsize
                    if audio.qsize() >= limit:
                        gap("queue_full_gaps")
                        return
                    audio.put_nowait((generation, bytes(data), at, now))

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
                    self.events.put(
                        VoiceEvent(
                            "ready", generation=self._generation, mic_epoch=mic_epoch
                        )
                    )
                while not stop_capture.is_set():
                    if not stream.active:
                        raise RuntimeError("The microphone stream ended.")
                    try:
                        generation, data, at, queued_at = audio.get(timeout=0.10)
                    except queue.Empty:
                        if candidate.followup is not None:
                            self._advance_followup(
                                candidate, segment, self._target, stop_capture
                            )
                        continue
                    with self._state:
                        if generation != self._generation:
                            continue
                        armed = self._target is not None
                        diagnostic_window = self._diagnostic_window
                    worker_started = time.perf_counter() if self._measure_audio else 0
                    if segment != generation:
                        revision = None
                        deferred_revision = False
                        if spare is not None:
                            if armed:
                                recognizer = self._recognizer(rate, armed=True)
                                if self._hands_free:
                                    if spare.done():
                                        revision = spare.result()
                                        spare = self._prepare_decoder(rate)
                                    else:
                                        # Stop must keep every frame, including
                                        # when a gap outruns decoder preparation.
                                        deferred_revision = True
                            else:
                                while not spare.done():
                                    if stop_capture.wait(0.01):
                                        return
                                    if generation != self._generation:
                                        break
                                if generation != self._generation:
                                    continue
                                recognizer = spare.result()
                                spare = self._prepare_decoder(rate)
                        elif self._hybrid:
                            recognizer = self._recognizer(rate, armed=armed)
                        else:
                            recognizer.Reset()
                        candidate = self._candidate(
                            rate,
                            armed=armed,
                            revision=revision,
                            defer_revision=deferred_revision,
                        )
                        segment = generation
                    elif deferred_revision and spare.done():
                        candidate.revision = spare.result()
                        spare = self._prepare_decoder(rate)
                        deferred_revision = False
                        # Never decode the suffix of speech that began while
                        # the revision decoder was unavailable.
                        candidate.draft_ready = False
                        candidate.draft_quiet_ms = 0
                        candidate.draft_verifier.clear()
                    setup_finished = time.perf_counter() if self._measure_audio else 0
                    filtered = (
                        suppressor.filter(data, at) if suppressor is not None else data
                    )
                    if filtered is not data:
                        with self._state:
                            self._filtered_frames += 1
                    echo_finished = time.perf_counter() if self._measure_audio else 0
                    if self._direct_questions:
                        candidate.commands_pending = audio.qsize
                    commands_finished = self._consume(
                        recognizer,
                        candidate,
                        generation,
                        filtered,
                        stop_capture,
                        raw=data if filtered is not data else None,
                        captured_at=at,
                    )
                    if self._measure_audio:
                        finished = time.perf_counter()
                        with self._state:
                            if diagnostic_window is self._diagnostic_window:
                                previous = self._diagnostics
                                self._diagnostics = replace(
                                    previous,
                                    max_generation_setup_ms=max(
                                        previous.max_generation_setup_ms,
                                        round((setup_finished - worker_started) * 1000),
                                    ),
                                    max_echo_ms=max(
                                        previous.max_echo_ms,
                                        round((echo_finished - setup_finished) * 1000),
                                    ),
                                    max_commands_ms=max(
                                        previous.max_commands_ms,
                                        round(
                                            (commands_finished - echo_finished) * 1000
                                        )
                                        if commands_finished is not None
                                        else 0,
                                    ),
                                    max_conversation_ms=max(
                                        previous.max_conversation_ms,
                                        round((finished - commands_finished) * 1000)
                                        if commands_finished is not None
                                        else 0,
                                    ),
                                    input_rate_hz=rate,
                                    max_queue_wait_ms=max(
                                        previous.max_queue_wait_ms,
                                        round((worker_started - queued_at) * 1000),
                                    ),
                                    max_worker_ms=max(
                                        previous.max_worker_ms,
                                        round((finished - worker_started) * 1000),
                                    ),
                                )
        except Exception as exc:  # noqa: BLE001 - report native audio and Vosk worker errors
            with self._state:
                if not stop_capture.is_set():
                    self._boundary()
                    self.events.put(
                        VoiceEvent(
                            "error",
                            str(exc),
                            generation=self._generation,
                            mic_epoch=mic_epoch,
                        )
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
            armed = self._target is not None
        source = str(path) if isinstance(path, Path) else path
        with wave.open(source, "rb") as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError("Expected 16-bit mono PCM WAV audio.")
            rate = audio.getframerate()
            recognizer = self._recognizer(rate, armed=armed)
            candidate = self._candidate(rate, armed=armed)
            while data := audio.readframes(max(1, rate // 20)):
                self._consume(recognizer, candidate, generation, data)
            self._accept(
                generation, json.loads(recognizer.FinalResult()), endpoint=False
            )
