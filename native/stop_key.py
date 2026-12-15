"""An explicitly armed Windows Stop shortcut on a private message thread."""

import argparse
import ctypes as c
import json
import sys
import threading
from ctypes import wintypes as w

SHORTCUT = "Ctrl+Alt+Shift+F10"
MODIFIERS = 0x0007
VK_F10 = 0x79
HOTKEY_ID = 0x4710
WM_HOTKEY = 0x0312
TIMEOUT = 3.0


class StopKeyError(RuntimeError):
    pass


def _matches(msg):
    expected = VK_F10 << 16 | MODIFIERS
    return (not msg.hWnd and msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID
            and msg.lParam in (expected, expected | 0x4000))


class _Win32:
    def __init__(self):
        if sys.platform != "win32":
            raise StopKeyError("The independent Stop shortcut requires Windows")
        self.user = c.WinDLL("user32", use_last_error=True)
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        signatures = [
            (self.user.RegisterHotKey, w.BOOL, w.HWND, c.c_int, w.UINT, w.UINT),
            (self.user.UnregisterHotKey, w.BOOL, w.HWND, c.c_int),
            (self.user.PeekMessageW, w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT),
            (self.user.PostThreadMessageW, w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM),
            (self.user.MsgWaitForMultipleObjectsEx, w.DWORD, w.DWORD, c.POINTER(w.HANDLE),
             w.DWORD, w.DWORD, w.DWORD),
            (self.kernel.CreateEventW, w.HANDLE, w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR),
            (self.kernel.SetEvent, w.BOOL, w.HANDLE),
            (self.kernel.CloseHandle, w.BOOL, w.HANDLE),
        ]
        for fn, result, *args in signatures:
            fn.restype, fn.argtypes = result, args

    @staticmethod
    def checked(result):
        if not result:
            raise c.WinError(c.get_last_error())
        return result

    def new_event(self):
        return self.checked(self.kernel.CreateEventW(None, True, False, None))

    def signal(self, event):
        self.checked(self.kernel.SetEvent(event))

    def dispose(self, event):
        self.checked(self.kernel.CloseHandle(event))

    def register(self):
        # Peek creates this thread's queue before the self-check can post to it.
        self.user.PeekMessageW(c.byref(w.MSG()), None, WM_HOTKEY, WM_HOTKEY, 0)
        self.checked(self.user.RegisterHotKey(None, HOTKEY_ID, MODIFIERS | 0x4000, VK_F10))

    def unregister(self):
        self.checked(self.user.UnregisterHotKey(None, HOTKEY_ID))

    def next(self, event):
        # Wait for the shutdown handle or a posted message on this thread.
        wait = self.user.MsgWaitForMultipleObjectsEx(1, c.byref(w.HANDLE(event)),
                                                     0xffffffff, 0x0088, 0x0004)
        if wait == 0:
            return None
        if wait != 1:
            raise c.WinError(c.get_last_error())
        msg = w.MSG()
        if not self.user.PeekMessageW(c.byref(msg), None, 0, 0, 1):
            return False
        if msg.message == 0x0012:  # An unexpected WM_QUIT invalidates the listener.
            raise StopKeyError("Stop message thread was asked to quit")
        return _matches(msg)

    def post_probe(self, tid):
        self.checked(self.user.PostThreadMessageW(tid, WM_HOTKEY, HOTKEY_ID, VK_F10 << 16 | MODIFIERS))


class GlobalStop:
    """Call start/close from the owner thread. The short callback runs on the listener."""

    def __init__(self, on_stop):
        if not callable(on_stop):
            raise TypeError("on_stop must be callable")
        self._on_stop = on_stop
        self._api = None
        self._thread = None
        self._event = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._closing = threading.Event()
        self._error = None

    def _run(self):
        registered = False
        callback_failed = False
        try:
            self._api.register()
            registered = True
            self._ready.set()
            while not self._closing.is_set():
                matched = self._api.next(self._event)
                if matched is None or self._closing.is_set():
                    break
                if matched:
                    try:
                        self._on_stop()
                    except Exception:
                        callback_failed = True
                        raise
        except Exception as error:
            self._error = error
            # Loss of the message pump after registration requests an immediate
            # stop. The callback must be idempotent, brief and thread-safe.
            if registered and not callback_failed and not self._closing.is_set():
                try:
                    self._on_stop()
                except Exception:
                    pass
        finally:
            try:
                if registered:
                    self._api.unregister()
            except Exception as error:
                self._error = error
            finally:
                self._ready.set()

    def start(self):
        with self._lock:
            if self._thread is not None:
                if self._thread.is_alive() and not self._closing.is_set() and not self._error:
                    return self
                raise StopKeyError("Close the previous Stop listener before rearming")
            try:
                if self._api is None:
                    self._api = _Win32()
                self._event = self._api.new_event()
                self._ready.clear()
                self._closing.clear()
                self._error = None
                self._thread = threading.Thread(target=self._run, name="Glide Stop", daemon=True)
                self._thread.start()
                if not self._ready.wait(TIMEOUT):
                    raise StopKeyError("Timed out registering " + SHORTCUT)
                if self._error:
                    raise self._error
                return self
            except Exception as error:
                self._cleanup()
                self._error = None
                raise StopKeyError(f"Cannot arm {SHORTCUT}: {error}") from error

    def _cleanup(self):
        self._closing.set()
        if self._thread is not None and self._thread.is_alive():
            self._api.signal(self._event)
            self._thread.join(TIMEOUT)
            if self._thread.is_alive():
                raise StopKeyError("Stop callback did not finish before the shutdown deadline")
        if self._event is not None:
            self._api.dispose(self._event)
        self._event = self._thread = None

    @property
    def active(self):
        thread = self._thread
        return bool(thread and thread.is_alive() and not self._error and not self._closing.is_set())

    def close(self):
        if self._thread is threading.current_thread():
            raise StopKeyError("Close the Stop listener from its owner thread")
        with self._lock:
            self._cleanup()
            if self._error is not None:
                error, self._error = self._error, None
                raise StopKeyError(f"Stop listener failed: {error}") from error


def verify():
    hit = threading.Event()
    first = GlobalStop(hit.set)
    other = GlobalStop(lambda: None)
    try:
        first.start()
        first.start()
        try:
            other.start()
        except StopKeyError as error:
            if getattr(error.__cause__, "winerror", None) != 1409:
                raise
        else:
            raise StopKeyError("Duplicate registration unexpectedly succeeded")
        first._api.post_probe(first._thread.native_id)
        if not hit.wait(TIMEOUT):
            raise StopKeyError("Own-queue probe timed out")
    finally:
        try:
            first.close()
        finally:
            other.close()
    replacement = GlobalStop(lambda: None)
    try:
        replacement.start()
    finally:
        replacement.close()
    return {"shortcut": SHORTCUT, "registered": True, "duplicate_denied": True,
            "own_queue_callback": True, "released_and_reacquired": True, "physical_input_tested": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", required=True, action="store_true")
    parser.parse_args()
    try:
        print(json.dumps(verify(), indent=2))
    except StopKeyError as error:
        raise SystemExit(str(error))
