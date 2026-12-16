"""Exercise revocation against a provider that cannot be interrupted mid-call."""

from threading import Event
from time import monotonic, sleep
from unittest import TestCase

from .steering import Steering
from .stream_types import Scene, Update

PCM = bytes(2400)


def wait(test):
    until = monotonic() + 3
    while not test():
        if monotonic() >= until:
            raise AssertionError("Timed out waiting for worker")
        sleep(0.005)


class Provider:
    def __init__(self):
        self.updates = []
        self.entered = Event()
        self.release = Event()
        self.closed = Event()

    def scene(self, scene):
        self.rev = scene.revision

    def audio(self, pcm):
        self.entered.set()
        self.release.wait(4)
        self.updates.append(Update("final", "Menu", self.rev))

    def poll(self):
        events, self.updates = self.updates, []
        return events

    def interrupt(self):
        raise RuntimeError("private provider information")

    def close(self):
        self.closed.set()


class SteeringTests(TestCase):
    def setUp(self):
        self.providers = []

        def create():
            provider = Provider()
            self.providers.append(provider)
            return provider

        self.s = Steering(create)

    def tearDown(self):
        self.s.close()
        for p in self.providers:
            p.release.set()
        self.assertTrue(self.s.wait_closed())

    def start(self, rev=1, labels=("Menu", "Toolbar")):
        self.s.begin(Scene(rev, b"same pixels", labels), consent=True)
        wait(lambda: self.s.ready)
        self.assertEqual(self.s.poll(), [Update("ready", revision=rev)])
        return self.providers[-1]

    def blocked(self):
        p = self.start()
        p.updates.append(Update("preview", "Toolbar", 1))
        wait(lambda: self.s.target == "Toolbar")
        self.assertTrue(self.s.send(1, 0, PCM))
        self.assertTrue(p.entered.wait(1))
        return p

    def test_consent_and_revocation(self):
        for flag in (1, False, None):
            with self.assertRaises(PermissionError):
                self.s.begin(Scene(1, b"view", ("Menu",)), consent=flag)
        self.assertEqual(self.providers, [])
        p = self.start()
        with self.assertRaises(ValueError):
            self.s.begin(Scene(1, b"view", ("Menu",)), consent=True)
        self.assertTrue(p.closed.wait(1))
        self.assertFalse(self.s.ready)

    def test_stop_does_not_wait_for_audio_and_rejects_late_events(self):
        p = self.blocked()
        self.s.stop()
        self.assertFalse(p.release.is_set())
        self.assertIsNone(self.s.target)
        self.assertFalse(self.s.send(1, 1, PCM))
        p.release.set()
        self.assertTrue(p.closed.wait(1))
        self.assertEqual(self.s.poll(), [Update("stopped", revision=1)])

    def test_replacements_coalesce_even_with_identical_pixels(self):
        p = self.blocked()
        for rev in (2, 3):
            self.s.begin(Scene(rev, b"same pixels", ("Menu", "Toolbar")), consent=True)
        self.assertIsNone(self.s.target)
        p.release.set()
        wait(lambda: self.s.ready)
        self.assertFalse(self.s.send(1, 1, PCM))
        self.assertEqual(self.s.poll(), [Update("ready", revision=3)])
        self.assertEqual([v.rev for v in self.providers], [1, 3])
        self.assertIsNone(self.s.target)

    def test_overflow(self):
        self.blocked()
        for i in range(1, 25):
            self.assertTrue(self.s.send(1, i, PCM))
        self.assertFalse(self.s.send(1, 25, PCM))
        self.assertIsNone(self.s.target)
        self.assertEqual(self.s.poll(), [Update("gap", revision=1)])

    def test_discontinuity(self):
        for rev, (seq, pcm) in enumerate(((1, PCM), (False, PCM), (0, b"")), 1):
            self.start(rev)
            self.assertFalse(self.s.send(rev, seq, pcm))
            self.assertFalse(self.s.ready)

    def test_untrusted_events_fail_closed(self):
        for rev, event in enumerate(
            ("menu", "Gone", "Menu", "bad", "flood", "broken"), 1
        ):
            p = self.start(rev, ("Menu", "menu") if rev == 3 else ("Menu",))
            p.updates = {
                "bad": [Update("execute", "Menu", rev)],
                "flood": [Update("partial", "", rev)] * 65,
                "broken": [None],
            }.get(event, [Update("preview", event, rev)])
            self.assertTrue(p.closed.wait(1))
            self.assertIsNone(self.s.target)
            self.assertEqual(self.s.poll(), [Update("error", revision=rev)])

    def test_new_speech_and_stale_answer(self):
        p = self.start()
        p.updates = [
            Update("preview", "Menu", 1),
            Update("final", "Toolbar", 1),
            Update("answer", "late", 0),
        ]
        wait(lambda: self.s.target == "Toolbar")
        p.updates.append(Update("speech", revision=1))
        wait(lambda: self.s.target is None)
        self.assertEqual(
            [e.kind for e in self.s.poll()], ["preview", "final", "speech"]
        )

    def test_close_is_terminal(self):
        p = self.blocked()
        self.s.close()
        with self.assertRaises(RuntimeError):
            self.start(2)
        p.release.set()
        self.assertTrue(self.s.wait_closed())
        self.assertIsNone(self.s.target)

    def test_stop_during_session_setup_prevents_scene_and_audio(self):
        entered = Event()
        exited = Event()
        provider = Provider()

        def connect(cancelled):
            entered.set()
            if cancelled.wait(1):
                exited.set()
            return True

        provider.wait_ready = connect
        stream = Steering(lambda: provider)
        try:
            stream.begin(Scene(1, b"view", ("Menu",)), consent=True)
            self.assertTrue(entered.wait(1))
            self.assertFalse(stream.ready)
            self.assertFalse(stream.send(1, 0, PCM))
            stream.stop()
            self.assertTrue(exited.wait(1))
            self.assertTrue(provider.closed.wait(1))
            self.assertFalse(hasattr(provider, "rev"))
        finally:
            stream.close()
            self.assertTrue(stream.wait_closed())

    def test_end_marker_and_sequence_are_ordered(self):
        p = self.start()
        calls = []
        p.audio = lambda pcm: calls.append(pcm)
        p.finish_input = lambda: calls.append("end")
        for i in range(3):
            self.assertTrue(self.s.send(1, i, bytes([i]) * 2400))
        self.assertTrue(self.s.finish_input(1, 3))
        wait(lambda: len(calls) == 4)
        self.assertEqual(calls, [bytes([i]) * 2400 for i in range(3)] + ["end"])
        self.assertFalse(self.s.send(1, 4, PCM))
        self.assertEqual(self.s.poll(), [Update("gap", revision=1)])

    def test_finish_does_not_displace_audio_in_a_full_queue(self):
        p = self.blocked()
        calls = []
        p.audio = lambda pcm: calls.append(pcm[0])
        p.finish_input = lambda: calls.append("end")
        for i in range(1, Steering.MAX_BLOCKS + 1):
            self.assertTrue(self.s.send(1, i, bytes([i]) * 2400))
        self.assertTrue(self.s.finish_input(1, Steering.MAX_BLOCKS + 1))
        p.release.set()
        wait(lambda: len(calls) == Steering.MAX_BLOCKS + 1)
        self.assertEqual(calls, [*range(1, Steering.MAX_BLOCKS + 1), "end"])

    def test_repeated_end_invalidates_queued_finish(self):
        p = self.blocked()
        finished = Event()
        p.finish_input = finished.set
        self.assertTrue(self.s.finish_input(1, 1))
        self.assertFalse(self.s.finish_input(1, 2))
        p.release.set()
        self.assertTrue(p.closed.wait(1))
        self.assertFalse(finished.is_set())
        self.assertEqual(self.s.poll(), [Update("gap", revision=1)])

    def test_stop_discards_queued_finish(self):
        p = self.blocked()
        finished = Event()
        p.finish_input = finished.set
        self.assertTrue(self.s.finish_input(1, 1))
        self.s.stop()
        p.release.set()
        self.assertTrue(p.closed.wait(1))
        self.assertFalse(finished.is_set())
        self.assertEqual(self.s.poll(), [Update("stopped", revision=1)])

    def test_unsupported_provider_and_empty_turn(self):
        self.start()
        self.assertFalse(self.s.finish_input(1, 0))
        self.assertEqual(self.s.poll(), [Update("gap", revision=1)])
        p = self.start(2)
        self.assertFalse(self.s.finish_input(1, 0))
        p.release.set()
        self.assertTrue(self.s.send(2, 0, PCM))
        self.assertTrue(self.s.finish_input(2, 1))
        self.assertTrue(p.closed.wait(1))
        self.assertEqual(self.s.poll(), [Update("error", revision=2)])
