"""Local, review-only voice and pixel session. All event payloads stay in memory."""

import queue
import re
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from voice.session import VoiceSession

from .realtime import fingerprint


@dataclass(frozen=True)
class ReviewTool:
    name: str
    target: str


@dataclass(frozen=True)
class SessionEvent:
    kind: str
    text: str = ""
    turn: int = 0
    frame: int = 0
    tool: ReviewTool | None = None
    mic_epoch: int | None = None


class LocalReview:
    """Offline literal phrase lookup; never guesses when matches are ambiguous."""

    def stream(self, draft, lines, stop):
        words = re.findall(r"\w+", draft.casefold())
        if " ".join(words) in {
            "what is on the screen",
            "what is on my screen",
            "what can you see",
            "what do you see",
            "what s on the screen",
            "what s on my screen",
        }:
            if not lines:
                yield "I don't see readable text. Share a window with visible labels."
                return
            yield "I can read the following text. "
            yield ". ".join(line[:120] for line in lines[:3])
            if len(lines) > 3:
                yield f". There are {len(lines) - 3} more lines."
            return
        matches = [
            line
            for line in lines
            if any(w in re.findall(r"\w+", line.casefold()) for w in words[-1:])
        ]
        if len(matches) == 1:
            yield "Found the visible line "
            yield matches[0] + "."
            yield ReviewTool("review_line", matches[0])
        else:
            yield "The shared view contains " + str(len(lines)) + " readable lines. "
            yield "Specify a unique visible label to review."


class DuplexSession:
    def __init__(
        self,
        model_path=None,
        tessdata_path=None,
        *,
        speak=False,
        provider=None,
        spotter_model=None,
        question_model=None,
        cross_check=False,
        direct_questions=False,
    ):
        self.voice = VoiceSession(
            model_path,
            vocabulary="hybrid",
            spotter_model=spotter_model,
            review_questions=True,
            question_model=question_model,
            cross_check=cross_check,
            direct_questions=direct_questions,
        )
        self.voice.set_hands_free(True)
        self._speak = speak is True
        self._tessdata = tessdata_path
        self._provider = provider if provider is not None else LocalReview()
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._events = deque(maxlen=128)
        self._frame = self._turn = 0
        self._mic_epoch = 0
        self._digest = self._lines = self._stop = None
        self._finished = False
        self._listening_for_question = False
        self._screen = None
        self._audio_thread = threading.Thread(target=self._listen, daemon=True)
        self._audio_thread.start()

    def _event(self, kind, text="", tool=None, *, mic_epoch=None):
        self._events.append(
            SessionEvent(kind, text, self._turn, self._frame, tool, mic_epoch)
        )

    def poll(self):
        with self._lock:
            result = [
                e
                for e in self._events
                if e.mic_epoch is None or e.mic_epoch == self._mic_epoch
            ]
            self._events.clear()
            # A microphone callback sets the token before its UI event is handled.
            if self._stop is not None and self._stop.is_set():
                result = [
                    e
                    for e in result
                    if e.kind
                    not in {"text", "tool", "done", "yield", "unheard", "suggestion"}
                ]
            return result

    def _check_open(self):
        if self._closed.is_set():
            raise RuntimeError("Session closed.")

    def _clear_followup(self):
        self._listening_for_question = False
        self._events = deque(
            (
                e
                for e in self._events
                if e.kind not in {"yield", "unheard", "suggestion"}
            ),
            maxlen=self._events.maxlen,
        )

    def set_yield_on_voice(self, enabled, *, followups=False):
        with self._lock:
            self._check_open()
            self.voice.set_yield_on_voice(enabled, followups=followups)
            if not followups:
                self._clear_followup()

    def set_speech(self, enabled):
        if type(enabled) is not bool:
            raise TypeError("Spoken replies need a boolean preference.")
        with self._lock:
            self._check_open()
            self._speak = enabled
            if not enabled:
                self.voice.silence()
                self.voice.dismiss_followup()
                self._clear_followup()

    def _next_mic_epoch(self, epoch):
        if epoch is None:
            return self._mic_epoch + 1
        if type(epoch) is not int or epoch <= self._mic_epoch:
            raise ValueError("Obsolete microphone setting.")
        return epoch

    def enable_microphone(self, *, consent=False, mic_epoch=None):
        with self._lock:
            self._check_open()
            epoch = self._next_mic_epoch(mic_epoch)
            self.voice.start(consent=consent, mic_epoch=epoch)
            self._mic_epoch = epoch

    def disable_microphone(self, *, mic_epoch=None):
        with self._lock:
            self._mic_epoch = self._next_mic_epoch(mic_epoch)
            self.voice.disable_input()
            self._clear_followup()

    def _listen(self):
        while not self._closed.is_set():
            try:
                event = self.voice.events.get(timeout=0.1)
            except queue.Empty:
                with self._lock:
                    if (
                        self._finished
                        and not self.voice.playback_pending()
                        and self.voice.disarm_finished(self._stop)
                    ):
                        self._finished = False
                        if self._listening_for_question:
                            self._listening_for_question = False
                            self._event(
                                "unheard",
                                "Follow-up ended. Type a question or start with Glide.",
                            )
                continue
            with self._lock:
                if self._closed.is_set():
                    return
                if event.kind == "speech_error":
                    self._event("error", "Local speech playback failed.")
                elif event.kind in {"revision", "stop"} and event.target is self._stop:
                    # The audio thread already stopped this exact turn. Revoking
                    # microphone consent can invalidate its queued replacement.
                    replace = event.kind == "revision" and self.voice.is_current(event)
                    self._invalidate("cancelled")
                    if replace:
                        self.submit(event.text)
                elif event.kind in {"error", "ready"}:
                    # Device state survives turn changes, but never a subsequent
                    # microphone preference. Preserve the source through room polling.
                    if event.mic_epoch == self._mic_epoch:
                        if event.kind == "error":
                            self._clear_followup()
                            self._event(
                                "error",
                                "Microphone or local speech model unavailable.",
                                mic_epoch=event.mic_epoch,
                            )
                        else:
                            self._event(
                                "ready", "Microphone ready.", mic_epoch=event.mic_epoch
                            )
                elif not self.voice.is_current(event):
                    continue
                elif event.kind in {"yield", "followup", "unheard"}:
                    if (
                        event.target is not self._stop
                        or self._stop is None
                        or self._stop.is_set()
                        or not self._finished
                    ):
                        continue
                    self._listening_for_question = event.kind == "yield"
                    if event.kind == "yield":
                        self._event("yield", "Reply quieted. Listening for a question…")
                    elif event.kind == "followup":
                        # Voice never inherits a one-use remote approval.
                        self.submit(event.text)
                    else:
                        self.voice.dismiss_followup()
                        self._event(
                            "unheard",
                            "I missed the question. Try typing it or start with Glide.",
                        )
                        if event.text:
                            self._event("suggestion", event.text)
                elif event.kind == "dictation" and event.target is None:
                    self.submit(event.text)

    def start_screen(self, capture, interval=0.4):
        """Capture on this session's worker. Pass a thread-safe, in-memory image source."""
        if not callable(capture) or not 0.04 <= interval <= 60:
            raise ValueError(
                "Provide a capture function and an interval of 0.04 to 60 seconds."
            )
        with self._lock:
            self._check_open()
            if self._screen is not None:
                raise RuntimeError("Screen capture is already enabled.")
            self._screen = threading.Event()
            threading.Thread(
                target=self._observe,
                args=(capture, interval, self._screen),
                daemon=True,
            ).start()

    def _observe(self, capture, interval, stop):
        from PIL import Image

        engine = None
        try:
            from tesserocr import OEM, PSM, PyTessBaseAPI

            engine = PyTessBaseAPI(
                path=str(Path(self._tessdata).resolve()),
                lang="eng",
                oem=OEM.LSTM_ONLY,
                psm=PSM.SPARSE_TEXT,
            )
            while not stop.is_set():
                image = capture()
                if image is None:
                    with self._lock:
                        if not stop.is_set() and self._digest is not None:
                            self._invalidate("stale")
                            self._frame += 1
                            self._digest = self._lines = None
                            self._event("screen")
                    stop.wait(interval)
                    continue
                if (
                    not isinstance(image, Image.Image)
                    or image.width * image.height > 24_000_000
                ):
                    raise ValueError("Invalid capture.")
                rgb = image.convert("RGB")
                # Hash full-resolution pixels and geometry even when OCR downsamples.
                digest = fingerprint(rgb)
                with self._lock:
                    if stop.is_set():
                        return
                    changed = digest != self._digest
                    if changed:
                        self._invalidate("stale")
                        self._frame += 1
                        self._digest, self._lines = digest, None
                if changed:
                    rgb.thumbnail((1920, 1440))
                    engine.SetImageBytes(
                        rgb.tobytes(), rgb.width, rgb.height, 3, rgb.width * 3
                    )
                    result = engine.GetUTF8Text()[:4096]
                    engine.Clear()
                    engine.ClearAdaptiveClassifier()
                    lines = tuple(
                        s.strip()[:240] for s in result.splitlines() if s.strip()
                    )[:48]
                    with self._lock:
                        if stop.is_set():
                            return
                        self._lines = lines
                        self._event("screen", "\n".join(lines))
                stop.wait(interval)
        except Exception:  # noqa: BLE001 - translate capture and native OCR failures
            with self._lock:
                if not stop.is_set():
                    self.stop_screen()
                    self._event("error", "Screen capture or local OCR failed.")
        finally:
            if engine is not None:
                engine.End()

    def stop_screen(self):
        with self._lock:
            if self._screen is None:
                return
            self._screen.set()
            self._screen = None
            self._invalidate("stale")
            self._frame += 1
            self._digest = self._lines = None
            self._events = deque(
                (e for e in self._events if e.kind != "screen"), maxlen=128
            )
            self._event("screen")

    def _invalidate(self, kind):
        if self._stop is None:
            return
        self._stop.set()
        self.voice.silence()
        self.voice.disarm()
        self._stop = None
        self._finished = False
        self._listening_for_question = False
        self._events = deque(
            (
                e
                for e in self._events
                if e.kind
                not in {"text", "tool", "done", "yield", "unheard", "suggestion"}
            ),
            maxlen=128,
        )
        self._event(kind)

    def cancel(self):
        with self._lock:
            self._invalidate("cancelled")

    def submit(self, text, *, provider=None, expected_pixels=None):
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 640:
            raise ValueError("Supply a draft of 1 to 640 characters.")
        with self._lock:
            self._check_open()
            if provider is not None and (
                expected_pixels is None or self._digest != expected_pixels
            ):
                raise ValueError("The shared frame changed.")
            if self._screen is not None and self._lines is None:
                self._event(
                    "error", "Wait for the first screen reading and submit again."
                )
                return None
            self._invalidate("cancelled")
            self._turn += 1
            stop = self._stop = threading.Event()
            self.voice.arm(stop)
            self._event("draft", text.strip())
            threading.Thread(
                target=self._respond,
                args=(
                    text.strip(),
                    self._lines or (),
                    stop,
                    provider if provider is not None else self._provider,
                ),
                daemon=True,
            ).start()
            return self._turn

    def _respond(self, draft, lines, stop, provider):
        answer = ""
        try:
            for item in provider.stream(draft, lines, stop):
                with self._lock:
                    if self._stop is not stop or stop.is_set():
                        return
                    if isinstance(item, ReviewTool):
                        if item.name != "review_line" or item.target not in lines:
                            raise ValueError("Unknown proposal.")
                        self._event("tool", tool=item)
                    elif isinstance(item, str) and len(answer) + len(item) <= 4096:
                        answer += item
                        self._event("text", answer)
                    else:
                        raise ValueError("Invalid provider reply.")
            with self._lock:
                if self._stop is stop and not stop.is_set():
                    self._finished = True
                    if self._speak and answer.strip():
                        self.voice.speak_text(answer.strip(), consent=True, target=stop)
                    else:
                        self.voice.disarm_finished(stop)
                        self._finished = False
                    self._event("done")
        except Exception:  # noqa: BLE001 - retire the provider without exposing content
            with self._lock:
                if self._stop is stop and not stop.is_set():
                    self._invalidate("cancelled")
                    self._event("error", "The response provider failed.")

    def close(self):
        with self._lock:
            self._closed.set()
            self.stop_screen()
            self._invalidate("cancelled")
            self.voice.close()
            self._events.clear()
