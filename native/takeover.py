"""Single-run cancellation from Windows session activity, without reading keys."""

import ctypes
import sys
import threading


def windows_reader():
    if sys.platform != "win32":
        raise OSError("Windows session activity is unavailable")

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("dwTime", ctypes.c_uint32)]

    read = ctypes.WinDLL("user32", use_last_error=True).GetLastInputInfo
    read.argtypes = [ctypes.POINTER(LastInput)]
    read.restype = ctypes.c_int

    def sample():
        record = LastInput(ctypes.sizeof(LastInput), 0)
        if not read(ctypes.byref(record)):
            raise ctypes.WinError(ctypes.get_last_error())
        return record.dwTime

    return sample


class TakeoverStop(threading.Event):
    """An opt-in event with an independent watcher and synchronous dispatch check.

    One instance per approved run. Nothing can clear or resume a stopped run.
    """

    def __init__(self, reader=None):
        super().__init__()
        self.reason = None
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._watcher = None
        self._read = self._initial = None
        try:
            self._read = windows_reader() if reader is None else reader
            self._initial = self._read()
        except Exception:  # noqa: BLE001 - any failed activity read must revoke the run
            self.reason = "unavailable"
            self.set()
            return
        self._watcher = threading.Thread(
            target=self._watch, name="Glide activity", daemon=True
        )
        self._watcher.start()

    def clear(self):
        raise RuntimeError("Review a fresh plan to resume")

    def _watch(self):
        while not self._done.wait(0.008) and not self.is_set():
            pass

    def is_set(self):
        with self._lock:
            if not super().is_set() and not self._done.is_set():
                try:
                    # Regressions and wraparound count too. Never infer activity
                    # type or persist the value.
                    if self._read() != self._initial:
                        self.reason = "input"
                        self.set()
                except Exception:  # noqa: BLE001 - any failed activity read must revoke the run
                    self.reason = "unavailable"
                    self.set()
            return super().is_set()

    def close(self):
        self._done.set()
        if self._watcher is not None:
            self._watcher.join()
        with self._lock:
            self._read = self._initial = None
