"""Run a local, attended check of interruption and follow-up recognition."""

import argparse
import json
import platform
import queue
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import font, ttk

from voice.question_mode import add_question_mode, check_question_mode
from voice.question_verifier import PARAKEET_ID

from .followup import confident_utterance
from .session import VoiceSession

CONTROL_SECONDS = 4
FOLLOWUP_SECONDS = 5
TRIALS = 3
SCORED_QUESTIONS = (
    "What is on the screen?",
    "Where is the menu?",
    "Can you read the text?",
)


def spoken_words(text):
    return re.findall(r"\w+(?:['’]\w+)*", text.casefold())


def _boundary_omission(expected, heard):
    if not heard:
        return None
    if heard == expected:
        return "exact"
    if len(heard) < 2:
        return "other"
    starts = [
        i
        for i in range(len(expected) - len(heard) + 1)
        if expected[i : i + len(heard)] == heard
    ]
    if len(starts) != 1:
        return "other"
    if starts[0] == 0:
        return "trailing"
    if starts[0] + len(heard) == len(expected):
        return "leading"
    return "both"


class QuestionScore:
    """One trial only. Never keep speech, decoder text or per-word confidence."""

    def __init__(self, expected, *, direct=False):
        self.direct = direct
        self.expected = spoken_words(expected)
        self.flags = {}

    def __call__(self, primary, other):
        if self.direct:
            omission = _boundary_omission(self.expected, spoken_words(other or ""))
            self.flags = {
                "direct_exact": omission == "exact" if omission is not None else None,
                "direct_boundary_omission": omission,
            }
            return
        self.flags = {
            "primary_exact": spoken_words(primary.get("text", "")) == self.expected,
            "primary_confident": confident_utterance(primary),
            "verifier_exact": spoken_words(other) == self.expected if other else None,
        }


class _ComparisonClips:
    """One bounded in-memory clip per turn, writable only by its own receiver."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clips = [None] * TRIALS
        self.active = None

    def receiver(self, trial):
        index = trial - 1
        with self.lock:
            self.active = index

        def receive(pcm, rate):
            if type(rate) is not int or not 8000 <= rate <= 192000:
                return
            if type(pcm) is not bytes or not 0 < len(pcm) <= 8 * rate or len(pcm) % 2:
                return
            with self.lock:
                if self.active == index and self.clips[index] is None:
                    self.clips[index] = (pcm, rate)

        return receive

    def seal(self):
        with self.lock:
            self.active = None

    def clear(self):
        with self.lock:
            self.active = None
            self.clips[:] = [None] * TRIALS


def _compare_after_closure(session, capture, show_words, cancelled, completed):
    try:
        from .compare_question import compare

        while not cancelled.is_set():
            if session.wait_for_input_stop(0.1):
                break
        if cancelled.is_set():
            return
        completed.put("microphone_closed")
        result = compare(
            session.question_comparison_model,
            capture.clips,
            SCORED_QUESTIONS,
            show_words=show_words,
            cancelled=cancelled,
        )
        if not cancelled.is_set():
            completed.put(result)
    except Exception:  # noqa: BLE001 - exclude local decoder details from the report
        if not cancelled.is_set():
            completed.put({"status": "error"})
    finally:
        capture.clear()


class ConversationCheck:
    def __init__(
        self,
        root,
        session,
        *,
        control_only=False,
        score_questions=False,
        cross_check=False,
        direct_questions=False,
        compare_questions=False,
        show_test_words=False,
    ):
        if compare_questions and not (score_questions and direct_questions):
            raise ValueError("Question comparison requires scored direct questions.")
        if show_test_words and not compare_questions:
            raise ValueError("Test words require question comparison.")
        if control_only and score_questions:
            raise ValueError(
                "The silent control and scored questions are separate modes."
            )
        self.trials = 0 if control_only else TRIALS
        self.control_trials = 0 if score_questions else 1
        self.score_questions = score_questions
        self.cross_check = cross_check
        self.direct_questions = direct_questions
        self.direct_model = "other"
        self.comparison = _ComparisonClips() if compare_questions else None
        self.cancel_comparison = threading.Event()
        self.comparison_done = queue.SimpleQueue()
        self.diagnostic = None
        self.diagnostic_words = None
        self.word_consent = (
            tk.BooleanVar(root, value=False) if show_test_words else None
        )
        self.include_words = False
        self.root = root
        self.session = session
        self.stage = "consent"
        self.deadline = time.monotonic() + 180
        self.target = None
        self.observation = None
        self.results = []
        self.status = None
        self.passed = False
        self.echo_available = False

        root.title("Glide conversation check")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.close())
        root.attributes("-topmost", True)
        self.lower_timer = root.after(900, self.release_topmost)

        default_font = font.nametofont("TkDefaultFont")
        title_font = default_font.copy()
        title_font.configure(size=abs(default_font.cget("size")) + 7, weight="bold")
        cue_font = default_font.copy()
        cue_font.configure(size=abs(default_font.cget("size")) + 3, weight="bold")
        line_height = default_font.metrics("linespace")
        width = min(line_height * 35, root.winfo_screenwidth() - 100)

        panel = ttk.Frame(root, padding=(24, 20))
        panel.pack(fill="both", expand=True)
        self.progress = tk.StringVar(value="Glide conversation check")
        ttk.Label(panel, textvariable=self.progress, font=title_font).pack(anchor="w")
        self.instruction = tk.StringVar(
            value="This local check uses your microphone and speaker. First, stay "
            "silent for one control. Then ask one question in each of three trials. "
            "The report records whether your questions were recognized. It contains "
            "no audio or transcripts."
        )
        if control_only:
            self.instruction.set(
                "Silent check only. Stay silent for four seconds while Glide speaks. "
                "Glide stops playback when the green cue ends. No questions in this check. "
                "The report contains only timing, levels and outcomes."
            )
        elif score_questions:
            self.instruction.set(
                "This local check uses your microphone and speaker. Read one displayed "
                "question aloud in each of three trials. The report records whether the "
                "words matched exactly. It contains no audio or transcripts."
            )
        if compare_questions:
            self.instruction.set(
                "This check holds three short microphone clips in memory and compares "
                "local transcriptions after the microphone closes. The report contains "
                "match scores. Closing the check discards the clips."
            )
        message = ttk.Frame(panel, width=width, height=line_height * 5)
        message.pack(fill="x", pady=(12, 0))
        message.pack_propagate(False)
        ttk.Label(
            message, textvariable=self.instruction, wraplength=width, justify="left"
        ).pack(anchor="w")

        self.words_box = None
        if self.word_consent is not None:
            self.words_box = ttk.Checkbutton(
                panel,
                text="Include recognized test words in the report",
                variable=self.word_consent,
            )
            self.words_box.pack(anchor="w")

        self.cue = tk.Label(panel, font=cue_font, padx=12, pady=12)
        self.cue.pack(fill="x", pady=(4, 15))
        self.show_cue("Microphone off")
        review = ttk.Frame(panel, height=line_height * 2)
        review.pack(fill="x")
        review.pack_propagate(False)
        self.review_buttons = []
        for caption, outcome in (
            ("Went quiet", "went_quiet"),
            ("Kept speaking", "kept_speaking"),
            ("Skip / mistimed", "skip_mistimed"),
        ):
            button = ttk.Button(
                review, text=caption, command=lambda value=outcome: self.confirm(value)
            )
            self.review_buttons.append(button)

        controls = ttk.Frame(panel)
        controls.pack(fill="x", pady=(7, 0))
        self.action = ttk.Button(
            controls, text="Enable microphone and speaker", command=self.start
        )
        self.action.pack(side="left")
        self.cancel = ttk.Button(controls, text="Decline", command=self.close)
        self.cancel.pack(side="right")
        root.update_idletasks()
        x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
        y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2)
        root.geometry(f"+{x}+{y}")
        root.lift()
        self.action.focus_set()
        self.poll_timer = root.after(35, self.tick)

    def release_topmost(self):
        self.lower_timer = None
        self.root.attributes("-topmost", False)

    def show_cue(self, text, *, green=False):
        background, foreground = (
            ("#096849", "white") if green else ("#e8eeeb", "#233c33")
        )
        self.cue.configure(text=text, bg=background, fg=foreground)

    def start(self):
        if self.stage == "consent":
            if self.words_box is not None:
                self.include_words = self.word_consent.get()
                self.words_box.pack_forget()
            self.stage = "opening"
            self.deadline = time.monotonic() + 25
            self.action.configure(state="disabled")
            self.cancel.configure(text="End check")
            self.instruction.set(
                "Starting local speech recognition and the playback reference."
            )
            self.show_cue("Opening microphone…")
            self.session.set_hands_free(True)
            self.session.set_yield_on_voice(True, followups=True)
            self.session.start(consent=True)
        elif self.stage == "ready":
            trial = len(self.results) + 1 - self.control_trials
            self.target = threading.Event()
            self.probe = None
            if self.score_questions:
                self.probe = QuestionScore(
                    SCORED_QUESTIONS[trial - 1], direct=self.direct_questions
                )
                if self.comparison is not None:
                    self.session.arm(
                        self.target,
                        question_probe=self.probe,
                        question_audio=self.comparison.receiver(trial),
                    )
                else:
                    self.session.arm(self.target, question_probe=self.probe)
            else:
                self.session.arm(self.target)
            self.before = self.session.filtered_frames
            self.observation = {
                "control": trial == 0,
                "trial": trial,
                "cue_ms": None,
                "yielded": False,
                "yield_detection_ms": None,
                "followup": False,
                "followup_ms": None,
                "unheard": False,
                "explicit_stop": False,
                "speaker_report": None,
            }
            if self.score_questions:
                self.observation["matched_exact"] = False
                self.observation["draft_exact"] = None
                if self.direct_questions:
                    self.observation["direct_boundary_omission"] = None
            self.cued_at = None
            self.yield_at = None
            self.playback_ended = None
            self.stage = "queued"
            self.deadline = time.monotonic() + 18
            self.action.configure(state="disabled")
            self.show_cue("Wait for green…")
            self.session.speak("conversation_check", consent=True)

    def ready(self):
        self.stage = "ready"
        self.deadline = time.monotonic() + 55
        trial = len(self.results) + 1 - self.control_trials
        if trial:
            self.progress.set(f"Question {trial} of {TRIALS}")
            if self.score_questions:
                self.instruction.set(
                    "When the cue turns green, read this question aloud once. "
                    "No wake word. Then pause.\n\n"
                    f"{SCORED_QUESTIONS[trial - 1]}"
                )
            else:
                self.instruction.set(
                    "When the cue turns green, ask any natural question once. "
                    "For example, “What is on the screen?” No wake word. Then pause."
                )
            self.action.configure(text=f"Start question {trial}", state="normal")
        else:
            self.progress.set("Silent control")
            self.instruction.set(
                "The speaker will play an announcement. Stay silent for all four "
                "seconds of the green cue. The app will stop the announcement "
                "automatically when green ends."
            )
            self.action.configure(text="Start silent control", state="normal")
        self.show_cue("Microphone on · Ready")
        self.action.focus_set()

    def green(self, now):
        self.stage = "green"
        self.cued_at = now
        control = self.observation["control"]
        self.deadline = now + (CONTROL_SECONDS if control else 18)
        self.show_cue(
            "Stay silent" if control else "Ask your question once", green=True
        )

    def collect(self):
        if self.comparison is not None:
            self.comparison.seal()
        observed = self.session.diagnostics()
        self.observation.update(
            cue_ms=(
                round(((self.yield_at or time.monotonic()) - self.cued_at) * 1000)
                if self.cued_at is not None
                else None
            ),
            playback_pending_before_cutoff=self.session.playback_pending(),
            capture_frames=observed.frames,
            signal_frames=observed.signal_frames,
            filtered_frames=max(0, self.session.filtered_frames - self.before),
            peak_dbfs=observed.peak_dbfs,
            gaps=observed.gaps,
            device_overflow_gaps=observed.device_overflow_gaps,
            device_status_gaps=observed.device_status_gaps,
            queue_full_gaps=observed.queue_full_gaps,
            max_queue_wait_ms=observed.max_queue_wait_ms,
            max_worker_ms=observed.max_worker_ms,
            input_rate_hz=observed.input_rate_hz,
        )
        if self.score_questions:
            self.observation.update(
                max_generation_setup_ms=observed.max_generation_setup_ms,
                max_echo_ms=observed.max_echo_ms,
                max_commands_ms=observed.max_commands_ms,
                max_conversation_ms=observed.max_conversation_ms,
            )
        self.session.disarm()
        self.session.silence()
        self.target = None

    def ask(self):
        self.collect()
        self.stage = "confirm"
        self.deadline = time.monotonic() + 55
        observation = self.observation
        if observation["explicit_stop"]:
            detail = "An explicit Stop was recognized. "
        elif observation["cue_ms"] is None:
            detail = "Playback ended before the green cue. "
        else:
            detail = ""
        prompt = (
            "The check stops sound when green ends. Did it cut out EARLY or "
            "keep speaking until the end of green?"
            if observation["control"]
            else "Did the speaker go quiet as you asked your question?"
        )
        self.instruction.set(
            detail + prompt + " Choose Skip / mistimed if you are unsure."
        )
        self.show_cue("What did you hear?")
        labels = (
            ("Stopped early", "Spoke until end")
            if observation["control"]
            else ("Went quiet", "Kept speaking")
        )
        for button, caption in zip(
            self.review_buttons, (*labels, "Skip / mistimed"), strict=True
        ):
            button.configure(text=caption)
            button.pack(side="left", padx=(0, 10))
        self.cue.focus_set()

    def confirm(self, outcome):
        self.observation["speaker_report"] = outcome
        self.results.append(self.observation)
        self.observation = None
        for button in self.review_buttons:
            button.pack_forget()
        if len(self.results) == self.trials + self.control_trials:
            if self.comparison is not None:
                self.session.close()
                self.stage = "comparing"
                self.deadline = time.monotonic() + 200
                self.progress.set("Comparing local transcriptions")
                self.instruction.set(
                    "The microphone is closing. Keep this window open for the local comparison."
                )
                self.show_cue("Finishing audio capture…")
                self.cancel.configure(text="End check")
                threading.Thread(
                    target=_compare_after_closure,
                    args=(
                        self.session,
                        self.comparison,
                        self.include_words,
                        self.cancel_comparison,
                        self.comparison_done,
                    ),
                    name="glide-question-comparison",
                    daemon=True,
                ).start()
                return
            self.finish(
                "completed",
                "All observations were recorded. You can close this window.",
            )
        else:
            self.ready()

    def finish(self, status, message):
        if self.status is not None:
            return
        if self.observation is not None:
            if self.target is not None:
                self.collect()
            self.results.append(self.observation)
            self.observation = None
        if self.stage == "comparing":
            if self.diagnostic is None:
                self.diagnostic = {
                    "status": "timed_out" if status == "timed_out" else "cancelled"
                }
        else:
            self.session.close()
        self.cancel_comparison.set()
        if self.comparison is not None:
            self.comparison.clear()
        self.stage = "finished"
        self.status = status
        self.deadline = time.monotonic() + 35
        complete = len(self.results) == self.trials + self.control_trials and all(
            row["speaker_report"] is not None for row in self.results
        )
        self.passed = (
            complete
            and all(
                not row["explicit_stop"] and row["cue_ms"] is not None
                for row in self.results
            )
            and (
                not self.control_trials
                or (
                    not self.results[0]["yielded"]
                    and self.results[0]["playback_pending_before_cutoff"]
                    and self.results[0]["cue_ms"] >= 1000 * CONTROL_SECONDS
                    and self.results[0]["speaker_report"] == "kept_speaking"
                )
            )
            and all(
                row["yielded"]
                and (
                    row.get("draft_offered") and not row["followup"]
                    if self.direct_model == PARAKEET_ID
                    else row["followup"]
                )
                and row["speaker_report"] == "went_quiet"
                and (
                    not self.score_questions
                    or (
                        row["gaps"] == 0
                        and (
                            row["draft_exact"]
                            if self.direct_model == PARAKEET_ID
                            else row["matched_exact"]
                        )
                    )
                )
                for row in self.results[self.control_trials :]
            )
        )
        self.progress.set("Check complete" if complete else "Check ended")
        self.instruction.set(message)
        self.show_cue("Microphone off")
        self.action.configure(state="disabled")
        self.cancel.configure(text="Close")
        for button in self.review_buttons:
            button.pack_forget()
        self.cancel.focus_set()
        report = {
            "protocol": "conversation_check",
            "version": 2,
            "control_only": self.trials == 0,
            "platform": platform.system(),
            "status": status,
            "complete": complete,
            "passed": self.passed,
            "echo_available": self.echo_available,
            "trials": self.results,
        }
        if self.score_questions:
            report.update(version=4, score_questions=True, cross_check=self.cross_check)
            if self.direct_questions:
                report.update(
                    version=6,
                    direct_questions=True,
                    direct_model=self.direct_model,
                    **(
                        {"direct_draft_only": True}
                        if self.direct_model == PARAKEET_ID
                        else {}
                    ),
                )
        if self.diagnostic is not None:
            report["diagnostic"] = self.diagnostic
            if self.include_words and self.diagnostic_words is not None:
                report["diagnostic_words"] = self.diagnostic_words
        print(json.dumps(report), flush=True)

    def close(self):
        self.finish("declined" if self.stage == "consent" else "ended_early", "")
        for timer in (self.lower_timer, self.poll_timer):
            if timer is not None:
                self.root.after_cancel(timer)
        self.root.destroy()

    def receive(self, event, now):
        if event.kind == "ready" and self.stage == "opening":
            if self.direct_questions:
                identity = self.session.question_model_id
                self.direct_model = (
                    identity
                    if identity in ("small.en", "base.en", PARAKEET_ID)
                    else "other"
                )
            self.echo_available = self.session.echo_available
            if self.echo_available:
                self.ready()
            else:
                self.finish(
                    "no_echo_reference", "The playback reference is unavailable."
                )
        elif event.kind in {"error", "speech_error"}:
            self.finish(
                "audio_error", "Could not open local audio or load the speech model."
            )
        elif self.target is not None and event.target is self.target:
            observation = self.observation
            if event.kind == "stop":
                observation["explicit_stop"] = True
                self.ask()
            elif event.kind == "yield" and not observation["yielded"]:
                observation["yielded"] = True
                observation["yield_detection_ms"] = event.latency_ms
                if self.stage == "queued" and observation["control"]:
                    self.green(now)
                if not observation["control"]:
                    self.yield_at = now
                    self.stage = "followup"
                    self.deadline = now + FOLLOWUP_SECONDS
                    self.show_cue("Waiting for recognition…")
            elif event.kind in {"followup", "unheard"} and self.stage == "followup":
                if now <= self.deadline:
                    observation["followup"] = event.kind == "followup"
                    observation["unheard"] = event.kind == "unheard"
                    if self.direct_model == PARAKEET_ID:
                        observation["draft_offered"] = observation["unheard"] and bool(
                            event.text
                        )
                    observation["followup_ms"] = round((now - self.yield_at) * 1000)
                    if self.probe is not None:
                        observation.update(self.probe.flags)
                    if self.score_questions and event.text:
                        expected = SCORED_QUESTIONS[observation["trial"] - 1]
                        field = (
                            "matched_exact"
                            if observation["followup"]
                            else "draft_exact"
                        )
                        observation[field] = spoken_words(event.text) == spoken_words(
                            expected
                        )
                self.ask()

    def tick(self):
        self.poll_timer = None
        now = time.monotonic()
        if self.stage == "comparing" and now < self.deadline:
            try:
                result = self.comparison_done.get_nowait()
            except queue.Empty:
                pass
            else:
                if result == "microphone_closed":
                    self.show_cue("Microphone off")
                    self.instruction.set(
                        "Comparing the three questions locally. You can end the comparison at any time."
                    )
                else:
                    self.diagnostic_words = (
                        result.get("words") if self.include_words else None
                    )
                    self.diagnostic = {
                        key: result[key]
                        for key in ("variants", "status")
                        if key in result
                    }
                    self.finish(
                        "completed",
                        "The local comparison failed. The three trial results are available."
                        if result.get("status") == "error"
                        else "Local comparison finished. You can close this window.",
                    )
        while self.stage not in {"finished", "comparing"}:
            try:
                event = self.session.events.get_nowait()
            except queue.Empty:
                break
            self.receive(event, now)

        if self.stage == "queued" and self.session.playing():
            self.green(now)
        elif (
            self.stage == "green"
            and not self.observation["control"]
            and not self.session.playback_pending()
        ):
            if self.playback_ended is None:
                # Cancellation and its event can arrive on either side of the poll.
                self.playback_ended = now
            elif now - self.playback_ended >= 0.12:
                self.ask()
        elif now >= self.deadline:
            if self.stage == "finished":
                self.close()
                return
            if self.stage in {"queued", "green", "followup"}:
                self.ask()
            else:
                self.finish(
                    "timed_out", "Time expired. The local audio devices are off."
                )
        self.poll_timer = self.root.after(35, self.tick)


def run(
    model,
    *,
    control_only=False,
    score_questions=False,
    question_model=None,
    cross_check=False,
    direct_questions=False,
    prefer_16khz=False,
    compare_questions=False,
    show_test_words=False,
):
    root = tk.Tk()
    session = VoiceSession(
        model,
        vocabulary="hybrid",
        diagnostics=True,
        prefer_16khz=prefer_16khz,
        review_questions=True,
        question_model=question_model,
        cross_check=cross_check,
        direct_questions=direct_questions,
    )
    try:
        check = ConversationCheck(
            root,
            session,
            control_only=control_only,
            score_questions=score_questions,
            cross_check=cross_check,
            direct_questions=direct_questions,
            compare_questions=compare_questions,
            show_test_words=show_test_words,
        )
        root.mainloop()
    finally:
        session.close()
    if check.status in {"declined", "ended_early", "timed_out"}:
        return 2
    return 0 if check.passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--question-model", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--control-only", action="store_true", help="run the silent control alone"
    )
    mode.add_argument(
        "--score-questions",
        action="store_true",
        help="score the words in three scripted questions",
    )
    add_question_mode(parser)
    parser.add_argument(
        "--compare-questions",
        action="store_true",
        help="Compare the three scored direct questions locally after capture closes",
    )
    parser.add_argument(
        "--show-test-words",
        action="store_true",
        help="Offer a separate checkbox to include test words in the local report",
    )
    parser.add_argument(
        "--prefer-16khz",
        action="store_true",
        help="Try 16 kHz microphone input when supported by the local device",
    )
    args = parser.parse_args()
    check_question_mode(parser, args)
    if args.compare_questions and not (args.score_questions and args.direct_questions):
        parser.error(
            "--compare-questions requires --score-questions and --direct-questions"
        )
    if args.show_test_words and not args.compare_questions:
        parser.error("--show-test-words requires --compare-questions")
    raise SystemExit(
        run(
            args.model,
            control_only=args.control_only,
            score_questions=args.score_questions,
            question_model=args.question_model,
            cross_check=args.cross_check,
            direct_questions=args.direct_questions,
            prefer_16khz=args.prefer_16khz,
            compare_questions=args.compare_questions,
            show_test_words=args.show_test_words,
        )
    )
