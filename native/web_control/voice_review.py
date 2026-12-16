"""A one-turn local recognizer can propose a review, but cannot run it."""

import base64
from pathlib import Path

from duplex.checked_stream import CheckedStream
from duplex.steer_verify import Verifier
from duplex.steering import Steering
from duplex.stream_types import Scene

from .voice_target import VoiceTargets


def load_models(model, weights):
    from vosk import Model, SetLogLevel

    SetLogLevel(-2)
    return Model(str(Path(model).resolve())), Verifier(Path(weights))


class SpokenReview:
    def __init__(self, session, models):
        self.session = session
        self.stream = Steering(lambda: CheckedStream(*models, consent=True))
        self.generation = None
        self.targets = None
        self.listening = False
        self.name = ""
        self.observed = set()
        self.session.page.on("close", lambda *_: self.stream.close())

    def clear(self):
        self.stream.stop()
        self.generation = self.targets = None
        self.name = ""
        self.listening = False

    def start(self, generation):
        self.clear()
        self.observed.clear()
        self.session.steps = []
        state = self.session.app("snapshot")
        visible = self.session.page.evaluate(
            "bounds=>bounds.map(voice.visible)", [b["bounds"] for b in state["buttons"]]
        )
        targets = VoiceTargets(state, visible=visible)
        if not targets.labels:
            raise ValueError("No unique button is available for a voice review.")
        self.generation = generation
        self.targets = targets
        self.listening = True
        # No screen capture. Only this local recognizer uses the button names.
        self.stream.begin(
            Scene(
                generation, b"local button labels", targets.labels, targets.ambiguous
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
            raise ValueError("Application changed. Voice selection cancelled.")
        if not self.listening:
            self._align()
            return
        packets = session.page.evaluate("g=>voice.drain(g)", generation)
        if packets is None:
            self.clear()
            return
        for sequence, data in packets:
            if not self.stream.send(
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
                self.name = event.text
            elif event.kind == "end":
                if not self.name:
                    raise ValueError(
                        "No confirmed button. Try again or type the instruction."
                    )
                ended = True
            elif event.kind in ("error", "gap", "stopped", "answer", "suggest"):
                raise ValueError("No confirmed button. Review cancelled.")

        if ended:
            if not self.stream.finish_if_current(generation, self.name):
                raise ValueError("Speech changed. Review cancelled.")
            self._propose()

    def _align(self):
        if not self.session.page.evaluate(
            "args=>voice.align(...args)",
            [self.generation, self.targets.bounds(self.name)],
        ):
            raise ValueError("Button no longer in view.")

    def _propose(self):
        self.listening = False
        session = self.session
        step = self.targets.resolve(self.name, session.app("snapshot"))
        if not session.page.evaluate(
            "args=>voice.finish(...args)",
            [self.generation, self.targets.bounds(self.name)],
        ):
            raise ValueError("Button no longer in view.")
        session.prepare([step], self.generation, self.targets.state)
        # Start on Stop so pressing Enter accidentally cannot approve a click.
        session.page.evaluate("by('stop').focus({preventScroll:true})")
        self._align()
