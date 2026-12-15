"""Race checks with deliberately late providers and a shared pixel source."""

import threading
import unittest
from contextlib import closing
from unittest.mock import patch

from voice.session import VoiceEvent, VoiceSession

from .check_session import Events
from .session import DuplexSession, ReviewTool


class SessionTests(unittest.TestCase):
    def test_question_is_scoped_to_idle_review(self):
        def send(voice, text, confidence=1.0, *, endpoint=True):
            result = {
                "text": text,
                "result": [{"word": w, "conf": confidence} for w in text.split()],
            }
            voice._accept(voice._generation, result, endpoint=endpoint)

        question = "glide what is on the screen"
        with closing(VoiceSession(vocabulary="hybrid")) as planner:
            planner.set_hands_free(True)
            send(planner, question)
            self.assertTrue(planner.events.empty())
        with closing(DuplexSession()) as session:
            voice = session.voice
            send(voice, question, endpoint=False)
            send(voice, question, 0.4)
            send(voice, "what is on the screen")
            send(voice, "glide approve all")
            send(voice, question)
            draft = Events(session).wait("draft")
            self.assertEqual((draft.text, draft.turn), ("what is on the screen", 1))

    def test_uncertain_followup_never_submits_without_local_review(self):
        with closing(DuplexSession()) as session:
            voice = session.voice
            target = threading.Event()
            with session._lock:
                session._stop = target
                session._finished = True
                voice.arm(target)
                suggestion = VoiceEvent(
                    "unheard", "which word is highlighted", target, voice._generation
                )
                voice.events.put(suggestion)
            poll = Events(session)
            result = poll.wait("suggestion", 2)
            self.assertEqual(result.text, suggestion.text)
            self.assertEqual(session._turn, 0)
            self.assertFalse(any(e.kind == "draft" for e in poll.pending))
            with session._lock:
                session._event("suggestion", suggestion.text)
                session.cancel()
                self.assertFalse(any(e.kind == "suggestion" for e in session.poll()))

    def test_late_worker_after_replacement(self):
        entered, release, exited = (threading.Event() for _ in range(3))

        class Provider:
            def stream(self, draft, lines, stop):
                if draft == "old":
                    entered.set()
                    release.wait(4)
                    try:
                        yield "obsolete"
                    finally:
                        exited.set()
                else:
                    yield "current"

        with closing(DuplexSession(provider=Provider())) as session:
            session.submit("old")
            self.assertTrue(entered.wait(2))
            new = session.submit("new")
            self.assertEqual(Events(session).wait("done").turn, new)
            release.set()
            self.assertTrue(exited.wait(2))
            self.assertFalse(session.poll())

    def test_untrusted_tool_fails_closed(self):
        class Provider:
            def stream(self, draft, lines, stop):
                yield "first chunk"
                yield ReviewTool("run", "external")

        with closing(DuplexSession(provider=Provider())) as session:
            session.submit("draft")
            poll = Events(session)
            with self.assertRaisesRegex(AssertionError, "provider failed"):
                poll.wait("done")
            self.assertFalse(any(e.kind in {"tool", "done"} for e in poll.pending))

    def test_revoked_or_replaced_turn_cannot_restart_speech(self):
        with closing(DuplexSession()) as session:
            target, newer = threading.Event(), threading.Event()
            with patch.object(session.voice._speech, "speak_text") as output:
                session.voice.arm(target)
                target.set()
                session.voice.speak_text("obsolete", consent=True, target=target)
                session.voice.arm(newer)
                session.voice.speak_text("obsolete", consent=True, target=target)
                output.assert_not_called()
                session.voice.speak_text("current", consent=True, target=newer)
                output.assert_called_once()

    def test_unsigned_speech_and_microphone(self):
        with closing(DuplexSession()) as session:
            with self.assertRaises(PermissionError):
                session.enable_microphone()
            with self.assertRaises(PermissionError):
                session.voice.speak_text("A reply")
            with self.assertRaises(ValueError):
                session.submit("   ")
            with self.assertRaises(TypeError):
                session.set_speech(1)
        with self.assertRaises(RuntimeError):
            session.submit("closed")


if __name__ == "__main__":
    unittest.main()
