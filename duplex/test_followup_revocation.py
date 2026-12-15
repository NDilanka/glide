"""Revocation across the follow-up decoder, listener and room event queue."""

import threading
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from voice.session import _StopCandidate
from voice.speech import _Playback

from .session import DuplexSession


class FollowupRevocationTests(unittest.TestCase):
    def revoke(self, session, action):
        if action == "microphone":
            session.disable_microphone()
        elif action == "mode":
            session.set_yield_on_voice(True, followups=False)
        elif action == "speech":
            session.set_speech(False)
        elif action == "stop":
            session.cancel()
        else:
            session.stop_screen()

    def exercise(self, action, *, pending):
        with (
            closing(DuplexSession()) as session,
            patch("voice.followup.Followup") as decoder,
            patch("voice.activity.SpeechActivity") as activity,
        ):
            activity.return_value.onset_ms = 50
            activity.return_value.feed.return_value = True
            started, release, yielded, queued = (threading.Event() for _ in range(4))

            def decode(block):
                started.set()
                release.wait(3)

            decoder.return_value.feed.side_effect = decode
            decoder.return_value.expired = True
            decoder.return_value.suggestion = "which word is highlighted"
            original = session._event

            def observed(kind, *args, **kwargs):
                original(kind, *args, **kwargs)
                if kind == "yield":
                    yielded.set()
                if kind == "suggestion":
                    queued.set()

            with patch.object(session, "_event", observed):
                with session._lock:
                    session._screen = threading.Event()
                    target = session._stop = threading.Event()
                    session._finished = True
                    session.set_yield_on_voice(True, followups=True)
                    voice = session.voice
                    voice.arm(target)
                    generation = voice._generation
                    capture = threading.Event()
                    candidate = _StopCandidate()
                    at = time.perf_counter()
                    voice._speech._playback = _Playback(
                        -16, None, dac_window=(at - 1, at + 1)
                    )
                    session._event("done")
                    voice._conversation(
                        candidate, generation, target, capture, bytes(1600), None, at
                    )
                    worker = candidate.followup
                try:
                    self.assertTrue(started.wait(2))
                    self.assertTrue(yielded.wait(2))
                    if not pending:
                        release.set()
                        worker.thread.join(2)
                        voice._advance_followup(candidate, generation, target, capture)
                        self.assertTrue(queued.wait(2))
                    self.revoke(session, action)
                    if pending:
                        self.assertTrue(worker.thread.is_alive())
                        release.set()
                        worker.thread.join(2)
                        voice._advance_followup(candidate, generation, target, capture)
                    self.assertFalse(session._listening_for_question)
                    kinds = [event.kind for event in session.poll()]
                    self.assertFalse(
                        {"unheard", "suggestion", "yield"}.intersection(kinds), kinds
                    )
                    self.assertTrue(voice.events.empty())
                    if action in {"microphone", "mode", "speech"}:
                        self.assertIn("done", kinds)
                        self.assertFalse(target.is_set())
                    else:
                        self.assertTrue(target.is_set())
                finally:
                    release.set()
                    worker.thread.join(2)

    def test_revoking_a_stalled_decoder(self):
        for action in ("microphone", "mode", "speech", "stop", "frame"):
            with self.subTest(action=action):
                self.exercise(action, pending=True)

    def test_revoking_a_queued_manual_review(self):
        for action in ("microphone", "mode", "speech", "stop", "frame"):
            with self.subTest(action=action):
                self.exercise(action, pending=False)
