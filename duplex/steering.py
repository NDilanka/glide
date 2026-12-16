"""Read-only voice steering, with one worker and revocable per-view lifetimes."""

import threading
from collections import deque
from collections.abc import Callable
from time import monotonic

from .stream_types import Scene, StreamProvider, Update


class Steering:
    """Own delivery and freshness independently of a potentially slow provider.

    Stop and frame invalidation never join an inference or network call. Even
    when one is blocked, only the newest explicitly enabled view is retained.
    A submitted audio packet is one 50 ms block of mono PCM16 at 24 kHz.
    """

    MAX_BLOCKS = 24
    MAX_UPDATES = 64
    MAX_LABEL_CHARACTERS = 160

    def __init__(self, factory: Callable[[], StreamProvider]):
        self._factory = factory
        self._cv = threading.Condition()
        self._blocks = deque()
        self._events = deque()
        self._generation = 0
        self._cancelled = threading.Event()
        self._scene = None
        self._revision = 0
        self._sequence = 0
        self._input_finished = False
        self._closed = False
        self._ready = False
        self._target = None
        self._worker = threading.Thread(
            target=self._run, name="glide-steering", daemon=True
        )
        self._worker.start()

    @property
    def target(self):
        with self._cv:
            return self._target

    @property
    def ready(self):
        with self._cv:
            return self._ready

    def _retire(self, reason):
        self._cancelled.set()
        self._generation += 1
        self._scene = None
        self._ready = False
        self._target = None
        self._blocks.clear()
        self._events.clear()
        self._events.append(Update(reason, revision=self._revision))
        self._cv.notify_all()

    def begin(self, scene: Scene, *, consent: bool):
        """Start a fresh view after the user explicitly enables this provider."""
        with self._cv:
            self._retire("clear")
            if self._closed:
                raise RuntimeError("The stream is closed.")
            if consent is not True:
                raise PermissionError("Streaming requires explicit consent.")
            if (
                type(scene) is not Scene
                or type(scene.revision) is not int
                or scene.revision <= self._revision
                or type(scene.png) is not bytes
                or not 0 < len(scene.png) <= 4_500_000
                or type(scene.labels) is not tuple
                or len(scene.labels) > 128
                or type(scene.ambiguous) is not tuple
                or len(scene.ambiguous) > 128
                or any(
                    type(t) is not str or not t.strip() or len(t) > self.MAX_LABEL_CHARACTERS
                    for t in scene.labels + scene.ambiguous
                )
            ):
                raise ValueError("A fresh, bounded scene is required.")
            self._events.clear()
            self._revision = scene.revision
            self._sequence = 0
            self._input_finished = False
            self._cancelled = threading.Event()
            self._scene = scene
            self._cv.notify_all()

    def send(self, revision: int, sequence: int, pcm: bytes) -> bool:
        """Refuse packets after stop. A hole in current audio revokes the turn."""
        return self._enqueue(revision, sequence, pcm, finish=False)

    def finish_input(self, revision: int, sequence: int) -> bool:
        """Queue a single local end marker after all captured audio packets."""
        return self._enqueue(revision, sequence, None, finish=True)

    def _enqueue(self, revision, sequence, pcm, *, finish):
        with self._cv:
            if (
                not self._ready
                or type(revision) is not int
                or revision != self._revision
            ):
                return False
            if (
                type(sequence) is not int
                or sequence != self._sequence
                or self._input_finished
                or (finish and not self._sequence)
                or (not finish and (type(pcm) is not bytes or len(pcm) != 2400))
                # The one terminal marker carries no audio. It remains
                # sequence-checked and subject to the same expiry as PCM.
                or (not finish and len(self._blocks) >= self.MAX_BLOCKS)
            ):
                self._retire("gap")
                return False
            self._input_finished = finish
            self._sequence += 1
            self._blocks.append((monotonic(), pcm))
            self._cv.notify()
            return True

    def stop(self):
        with self._cv:
            self._retire("stopped")

    def poll(self) -> list[Update]:
        with self._cv:
            result = list(self._events)
            self._events.clear()
            return result

    def finish_if_current(self, revision, label):
        """Atomically end one-shot listening if no newer update has arrived."""
        with self._cv:
            if (
                not self._ready
                or revision != self._revision
                or not label
                or self._target != label
                or self._events
            ):
                return False
            self._retire("stopped")
            return True

    def close(self):
        with self._cv:
            self._closed = True
            self._retire("stopped")

    def wait_closed(self, timeout=2):
        self._worker.join(timeout)
        return not self._worker.is_alive()

    def _accept(self, scene, event):
        if type(event) is not Update or type(event.revision) is not int:
            self._retire("error")
            return
        if event.revision != scene.revision:
            return
        if (
            type(event.text) is not str
            or len(event.text) > 2048
            or event.kind
            not in (
                "speech",
                "clear",
                "partial",
                "preview",
                "suggest",
                "final",
                "answer",
                "end",
            )
            or len(self._events) >= self.MAX_UPDATES
        ):
            self._retire("error")
            return
        if event.kind in ("preview", "suggest", "final"):
            matches = [t for t in scene.labels if t.casefold() == event.text.casefold()]
            if (
                len(matches) != 1
                or matches[0] != event.text
                or any(t.casefold() == event.text.casefold() for t in scene.ambiguous)
            ):
                self._retire("error")
                return
            self._target = None if event.kind == "suggest" else event.text
        elif event.kind in ("clear", "speech", "answer"):
            self._target = None
        self._events.append(event)

    def _run(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or self._scene is not None)
                if self._closed:
                    return
                scene = self._scene
                generation = self._generation
                cancelled = self._cancelled
            provider = None
            try:
                provider = self._factory()
                with self._cv:
                    if generation != self._generation:
                        continue
                wait_ready = getattr(provider, "wait_ready", None)
                if wait_ready is not None and not wait_ready(cancelled):
                    raise RuntimeError("Provider did not become ready.")
                if cancelled.is_set():
                    continue
                provider.scene(scene)
                with self._cv:
                    if generation != self._generation:
                        continue
                    self._ready = True
                    self._events.append(Update("ready", revision=scene.revision))
                while True:
                    with self._cv:
                        if generation != self._generation:
                            break
                        if not self._blocks:
                            self._cv.wait(0.015)
                        if generation != self._generation:
                            break
                        block = self._blocks.popleft() if self._blocks else None
                        if block and monotonic() - block[0] > self.MAX_BLOCKS * 0.05:
                            self._retire("gap")
                            break
                    if block:
                        if block[1] is None:
                            # Only explicit-boundary providers implement this
                            # optional operation. Other providers fail closed.
                            provider.finish_input()
                        else:
                            provider.audio(block[1])
                    for event in provider.poll():
                        with self._cv:
                            if generation != self._generation:
                                break
                            self._accept(scene, event)
            except Exception:  # noqa: BLE001 - don't expose provider details
                with self._cv:
                    if generation == self._generation:
                        self._retire("error")
            finally:
                if provider is not None:
                    for cleanup in (provider.interrupt, provider.close):
                        try:
                            cleanup()
                        except Exception:  # noqa: BLE001, S110 - attempt both independently
                            pass
