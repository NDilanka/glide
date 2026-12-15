"""Exercise ownership and failure paths without access to an operating-system keyboard."""

import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from native import stop_key as sk


class Duplicate(OSError):
    winerror = 1409


class FakeAPI:
    def __init__(self):
        self.lock = threading.Lock()
        self.owner = None
        self.queues = {}
        self.registrations = self.releases = self.handles = 0
        self.ended = threading.Event()

    def new_event(self):
        self.handles += 1
        return queue.Queue()

    def signal(self, event):
        event.put(None)

    def dispose(self, event):
        self.handles -= 1

    def register(self):
        with self.lock:
            if self.owner:
                raise Duplicate("Already registered")
            self.owner = threading.get_native_id()
            self.registrations += 1

    def unregister(self):
        with self.lock:
            assert self.owner == threading.get_native_id()
            self.owner = None
            self.releases += 1
            self.ended.set()

    def next(self, event):
        self.queues[threading.get_native_id()] = event
        item = event.get(timeout=3)
        if isinstance(item, Exception):
            raise item
        return item

    def post_probe(self, tid):
        self.queues[tid].put(True)


class HotkeyTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeAPI()
        factory = patch.object(sk, "_Win32", return_value=self.api)
        factory.start()
        self.addCleanup(factory.stop)

    def test_full_duplicate_and_reacquire(self):
        result = sk.verify()
        self.assertTrue(result["duplicate_denied"])
        self.assertFalse(result["physical_input_tested"])
        self.assertEqual((self.api.registrations, self.api.releases, self.api.handles), (2, 2, 0))

    def test_stop_on_worker_and_clean_restart(self):
        event = threading.Event()
        tids = []
        def callback():
            tids.append(threading.get_native_id())
            event.set()
        stop = sk.GlobalStop(callback)
        self.assertIsNone(self.api.owner)
        try:
            stop.start()
            stop.start()
            stop._event.put(False)
            stop._event.put(True)
            self.assertTrue(event.wait(1))
            self.assertEqual(tids, [self.api.owner])
            self.assertNotEqual(tids[0], threading.get_native_id())
        finally:
            stop.close()
        stop.close()
        stop.start()
        stop.close()
        self.assertEqual((self.api.registrations, self.api.releases, self.api.handles), (2, 2, 0))

    def test_pump_failure_stops_and_releases(self):
        event = threading.Event()
        stop = sk.GlobalStop(event.set).start()
        stop._event.put(RuntimeError("wait failed"))
        self.assertTrue(event.wait(1))
        self.assertTrue(self.api.ended.wait(1))
        with self.assertRaisesRegex(sk.StopKeyError, "wait failed"):
            stop.close()
        self.assertEqual(self.api.handles, 0)

    def test_only_the_registered_thread_message_matches(self):
        base = dict(hWnd=0, message=sk.WM_HOTKEY, wParam=sk.HOTKEY_ID,
                    lParam=sk.VK_F10 << 16 | sk.MODIFIERS)
        self.assertTrue(sk._matches(SimpleNamespace(**base)))
        for key, val in [("hWnd", 2), ("message", 0x100), ("wParam", 1), ("lParam", 0)]:
            self.assertFalse(sk._matches(SimpleNamespace(**(base | {key: val}))))


if __name__ == "__main__":
    unittest.main()
