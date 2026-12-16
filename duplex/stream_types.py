"""Immutable events for a read-only, streaming audio and screen session."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Scene:
    revision: int
    png: bytes = field(repr=False)
    labels: tuple[str, ...] = field(repr=False)
    ambiguous: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Update:
    kind: str
    text: str = field(default="", repr=False)
    revision: int = 0


class StreamProvider(Protocol):
    """One serialized input stream and a nonblocking queue of observations."""

    def scene(self, scene: Scene) -> None: ...
    def audio(self, pcm: bytes) -> None: ...
    def poll(self) -> list[Update]: ...
    def interrupt(self) -> None: ...
    def close(self) -> None: ...
