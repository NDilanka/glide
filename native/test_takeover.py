import threading
import unittest

from native.takeover import TakeoverStop


class TakeoverTests(unittest.TestCase):
    def armed(self, reader):
        guard = TakeoverStop(reader)
        self.addCleanup(guard.close)
        return guard

    def test_regression_wrap_and_increase_latch_until_fresh_approval(self):
        for before, after in ((123, 124), (8, 1), (2**32 - 1, 0)):
            tick = [before]
            stop = self.armed(lambda tick=tick: tick[0])
            self.assertFalse(stop.is_set())
            tick[0] = after
            self.assertTrue(stop.is_set())
            tick[0] = before
            self.assertTrue(stop.is_set())
            self.assertEqual(stop.reason, "input")
            with self.assertRaises(RuntimeError):
                stop.clear()
            self.assertFalse(self.armed(lambda tick=tick: tick[0]).is_set())

    def test_wait_wakes_without_ui_polling(self):
        change = threading.Event()
        stop = self.armed(change.is_set)
        change.set()
        self.assertTrue(stop.wait(1))
        self.assertEqual(stop.reason, "input")

    def test_fail_closed_and_dispose(self):
        def fail():
            raise OSError("read failed")

        stop = self.armed(fail)
        self.assertTrue(stop.is_set())
        self.assertEqual(stop.reason, "unavailable")
        tick = iter([345])
        active = self.armed(lambda: next(tick))
        self.assertTrue(active.is_set())
        self.assertEqual(active.reason, "unavailable")
        active.close()
        self.assertFalse(active._watcher.is_alive())

    def test_completed_job_ignores_later_activity(self):
        tick = [70]
        done = self.armed(lambda tick=tick: tick[0])
        done.close()
        tick[0] += 1
        self.assertFalse(done.is_set())
        self.assertIsNone(done._initial)
        self.assertIsNone(done._read)
