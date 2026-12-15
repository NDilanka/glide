"""Decode one bounded JSONL record and enforce an immutable fixture route."""

import json
import time
from dataclasses import dataclass
from enum import Enum

NOTES = ("Coral", "Fern", "Quartz")
MAX_FRAME = 192


class Decision(str, Enum):
    PROCEED = "proceed"
    HOLD = "hold"
    STOP = "stop"


class Rejected(ValueError):
    pass


@dataclass(frozen=True)
class PinApproval:
    note: str

    def __post_init__(self):
        if self.note not in NOTES:
            raise ValueError("unknown Notes fixture title")

    @property
    def note_id(self):
        return self.note.lower()

    @property
    def route(self):
        return ("Notes", self.note, "Pin")

    @property
    def events(self):
        return ("launch-notes", f"note-{self.note_id}", "pin-note")


DEFAULT_APPROVAL = PinApproval("Quartz")


@dataclass(frozen=True)
class Command:
    seq: int
    session: str
    op: str
    label: str


def unique_pairs(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise Rejected("malformed")
    return data


def decode(raw):
    if (
        type(raw) is not bytes
        or len(raw) > MAX_FRAME
        or not raw.endswith(b"\n")
        or raw.count(b"\n") != 1
    ):
        raise Rejected("malformed")
    try:
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Rejected("malformed") from exc
    if type(obj) is not dict or set(obj) != {"seq", "session", "op", "label"}:
        raise Rejected("malformed")
    if type(obj["seq"]) is not int or not all(
        type(obj[k]) is str for k in ("session", "op", "label")
    ):
        raise Rejected("malformed")
    return Command(**obj)


def decide(snapshot, index, approval=DEFAULT_APPROVAL):
    """Independent rule uses read-only fixture feedback to veto unexpected state."""
    if index > len(approval.route):
        return Decision.STOP
    targets = [click["target"] for click in snapshot["clicks"]]
    note = next((note for note in snapshot["notes"] if note["id"] == approval.note_id), None)
    if note is None or note["pinned"] != (index == len(approval.route)):
        return Decision.STOP
    if targets != list(approval.events[:index]) or snapshot["focus"] != (
        "notes" if index else None
    ):
        return Decision.HOLD
    return Decision.PROCEED


class Gate:
    """Single-consumer gate. Any refusal or failed delivery terminates the turn."""

    def __init__(self, session, stop, until, approval=DEFAULT_APPROVAL):
        self.session = session
        self.stop = stop
        self.until = until
        self.route = approval.route
        self.index = 0
        self.closed = False
        self.pending = False

    def authorize(self, command, decision):
        reason = None
        if self.stop.is_set():
            reason = "cancelled"
        elif self.closed or self.pending:
            reason = "closed"
        elif command.session != self.session or time.monotonic() >= self.until:
            reason = "stale"
        elif command.seq != self.index:
            reason = "order"
        elif self.index == len(self.route):
            if (command.op, command.label) != ("end", ""):
                reason = "scope"
        elif (command.op, command.label) != ("click_label", self.route[self.index]):
            reason = "scope"
        if reason is None and decision is not Decision.PROCEED:
            reason = "policy"
        if reason is not None:
            self.closed = True
            raise Rejected(reason)
        if command.op == "end":
            self.closed = True
            return None
        # Dispatch the locally frozen argument, never a model-produced argument.
        self.pending = True
        return self.route[self.index]

    def acknowledge(self, accepted):
        if (
            self.closed
            or not self.pending
            or self.stop.is_set()
            or accepted is not True
        ):
            self.closed = True
            raise Rejected("cancelled" if self.stop.is_set() else "delivery")
        self.pending = False
        self.index += 1
