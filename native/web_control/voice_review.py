"""A one-turn local recognizer can propose a review, but cannot run it."""

import base64
from pathlib import Path

from duplex.review_stream import ManualReviewStream, ReviewStream
from duplex.steer_verify import Verifier
from duplex.steering import Steering
from duplex.stream_types import Scene

from .voice_target import VoiceTargets


def load_models(model, weights, *, review_parakeet=None):
    from vosk import Model, SetLogLevel

    SetLogLevel(-2)
    verifier = Verifier(Path(weights))
    if review_parakeet is not None:
        from duplex.paired_review import PairedVerifier
        from duplex.parakeet import Parakeet

        verifier = PairedVerifier(verifier, Parakeet(Path(review_parakeet)))
    return Model(str(Path(model).resolve())), verifier


class SpokenReview:
    def __init__(self, session, models):
        self.session = session
        self.manual = False
        self.extended_pauses = False
        self.sealed = False
        self.stream = Steering(
            lambda: (ManualReviewStream if self.manual else ReviewStream)(
                *models, consent=True, extended_pauses=self.extended_pauses
            )
        )
        self.generation = None
        self.targets = None
        self.listening = False
        self.choosing = False
        self.name = ""
        self.observed = set()
        self.session.page.on("close", lambda *_: self.stream.close())

    def clear(self):
        self.stream.stop()
        self.generation = self.targets = None
        self.name = ""
        self.listening = False
        self.choosing = False

    def _begin(self, generation):
        self.clear()
        self.observed.clear()
        self.session.steps = []
        state = self.session.app("snapshot")
        visible = self.session.page.evaluate(
            "bounds=>bounds.map(voice.visible)", [b["bounds"] for b in state["buttons"]]
        )
        targets = VoiceTargets(state, visible=visible)
        if not targets.labels:
            raise ValueError("No unique visible button is available to review.")
        self.generation = generation
        self.targets = targets

    def typed_locator(self, generation, request):
        """Handle a location request, leaving other action syntax to its own planner."""
        from duplex.steer_consensus import _REPORTED, _REQUEST, _VETO, _words
        from duplex.steer_typed import typed

        text = _words(request)
        if not _REQUEST.match(text):
            # Notes and clear are overlay-only. Reported or negated words
            # cannot become a different action by falling through to planning.
            kind, _ = typed(request, ())
            if (
                kind != "abstain"
                or _REPORTED.search(text)
                or _VETO.search(text)
                or text.startswith(('"', "'", "“", "‘"))
            ):
                raise ValueError("Name one visible button to review.")
            return False

        self._begin(generation)
        # A blocked literal still competes with a shorter label, including
        # when a role such as "tab" is part of the visible button's name.
        labels = self.targets.labels + self.targets.ambiguous * 2
        kind, name = typed(request, labels)
        if kind != "point" or name not in self.targets.labels:
            raise ValueError("Name one unique visible button to review.")
        self.name = name
        self._propose()
        return True

    def open_choices(self, generation):
        self._begin(generation)
        self.choosing = True
        if not self.session.page.evaluate(
            "openChoices", [generation, self.targets.labels]
        ):
            raise ValueError("Selection cancelled.")

    def pick(self, generation, index):
        if (
            not self.choosing
            or self.generation != generation
            or type(index) is not int
            or not 0 <= index < len(self.targets.labels)
        ):
            raise ValueError("Selection expired. Choose again.")
        self.choosing = False
        self.name = self.targets.labels[index]
        self._propose()

    def start(self, generation, *, manual=False, extended_pauses=False):
        self._begin(generation)
        self.manual = manual is True
        self.extended_pauses = not self.manual and extended_pauses is True
        self.sealed = False
        self.listening = True
        # No screen capture. Only this local recognizer uses the button names.
        self.stream.begin(
            Scene(
                generation,
                b"local button labels",
                self.targets.labels,
                self.targets.ambiguous,
            ),
            consent=True,
        )

    def _display(self, text, name=""):
        bounds = self.targets.bounds(name) if name else None
        self.session.page.evaluate(
            "args=>voice.show(...args)", [self.generation, text, bounds]
        )

    def tick(self, generation):
        if self.generation is None:
            return
        if generation != self.generation:
            self.clear()
            return
        session = self.session
        if session.app("snapshot") != self.targets.state:
            raise ValueError("Application changed. Selection cancelled.")
        if self.choosing:
            return
        if not self.listening:
            self._align()
            return
        packets = session.page.evaluate("g=>voice.drain(g)", generation)
        if packets is None:
            self.clear()
            return
        for sequence, data in packets:
            if data is None:
                if not self.manual or not self.stream.finish_input(
                    generation, sequence
                ):
                    raise ValueError("Incomplete voice request. Review cancelled.")
                self.sealed = True
                continue
            if self.sealed or not self.stream.send(
                generation, sequence, base64.b64decode(data, validate=True)
            ):
                raise ValueError("Audio interrupted. Request cancelled.")
        ended = False
        for event in self.stream.poll():
            if event.revision != generation:
                continue
            self.observed.add(event.kind)
            if ended:
                raise ValueError("New speech or update. Review cancelled.")
            if event.kind in ("speech", "clear", "preview"):
                self.name = ""
            if event.kind == "ready":
                session.page.evaluate("g=>voice.ready(g)", generation)
            elif event.kind == "speech":
                self._display("Listening for one button…")
            elif event.kind == "preview":
                self._display(f"Possible match · {event.text}", event.text)
            elif event.kind == "clear":
                self._display("Checking speech locally…")
            elif event.kind == "final":
                if self.manual and not self.sealed:
                    raise ValueError("Wait for Done speaking before review.")
                self.name = event.text
            elif event.kind == "end":
                if not self.name:
                    raise ValueError(self._miss_message())
                ended = True
            elif event.kind in ("error", "gap", "stopped", "answer", "suggest"):
                raise ValueError(self._miss_message())

        if ended:
            if not self.stream.finish_if_current(generation, self.name):
                raise ValueError("Speech changed. Review cancelled.")
            self._propose()

    def _miss_message(self):
        if self.session.page.evaluate("!by('choose').hidden"):
            return "No confirmed button. Type “Show” and the button name, then choose Review, or use Choose from list."
        return "No confirmed button. Try again."

    def _align(self):
        if not self.session.page.evaluate(
            "args=>voice.align(...args)",
            [self.generation, self.targets.bounds(self.name)],
        ):
            raise ValueError("Button no longer in view.")

    def _propose(self):
        session = self.session
        step = self.targets.resolve(self.name, session.app("snapshot"))
        bounds = self.targets.bounds(self.name)
        if self.listening:
            visible = session.page.evaluate(
                "args=>voice.finish(...args)", [self.generation, bounds]
            )
        else:
            visible = session.page.evaluate("bounds=>voice.visible(bounds)", bounds)
        if not visible:
            raise ValueError("Button no longer in view.")
        self.listening = False
        session.prepare([step], self.generation, self.targets.state)
        # Start on Stop so pressing Enter accidentally cannot approve a click.
        session.page.evaluate("by('stop').focus({preventScroll:true})")
        self._align()
