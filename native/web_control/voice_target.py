"""Bind a local provider's final button name to the scene offered for review."""

import re

from duplex.local_stream import _words

# Ordinary English button names, allowing common separators and contractions.
# Symbols with other meanings (e.g. C++) cannot be dropped to produce a target.
_NAME = re.compile(r"[a-zA-Z0-9'’ .,!?:;‐‑–—-]+")


class VoiceTargets:
    """A browser snapshot and the exact names the local provider may propose."""

    def __init__(self, state, *, visible=None):
        self.state = state
        self._bounds = {}
        blocked = {}
        for index, button in enumerate(state["buttons"]):
            if visible is not None and not visible[index]:
                continue
            label = button["label"]
            if len(label) > 96 or not _NAME.fullmatch(label):
                continue
            words = _words(label)
            if not words or len(words.split()) > 8:
                continue
            if button["ambiguous"]:
                blocked.setdefault(words, label)
            else:
                self._bounds[label] = tuple(button["bounds"])
        self.labels = tuple(self._bounds)
        self.ambiguous = tuple(blocked.values())
        if len(self.labels) + len(self.ambiguous) > 48:
            raise ValueError(
                "More than 48 visible button names. Narrow the view first."
            )

    def bounds(self, label):
        """Visible (left, top, width, height) in CSS pixels of the app frame."""
        if not isinstance(label, str) or label not in self._bounds:
            raise ValueError("Name one unique, visible button.")
        return self._bounds[label]

    def resolve(self, label, current):
        """Return one proposal for the existing review UI, bound to the original view."""
        if self.state != current:
            raise ValueError("Application changed. Review again.")
        self.bounds(label)
        return {"kind": "click", "label": label, "value": "", "expect": None}
