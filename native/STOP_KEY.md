# Independent Windows Stop

Create a listener only after the user opts in. `start()` waits for Windows to reserve **Ctrl+Alt+Shift+F10** and returns the listener. If registration fails, keep execution disarmed and display the `StopKeyError`. Calling `start()` twice on the same active listener keeps its single registration.

```python
import threading
from native.stop_key import GlobalStop

stop_requested = threading.Event()
listener = GlobalStop(stop_requested.set)
try:
    listener.start()
    # The execution worker checks stop_requested before each action.
finally:
    listener.close()
```

Run the callback on the listener thread. It must return promptly and can set a cancellation event or enqueue a notification for Tk. Tk widgets and close/rearm operations belong on the owner thread. An unexpected message-loop failure invokes Stop and releases the shortcut. `close()` signals a kernel event, waits for the listener to unregister and joins the thread. An unresponsive callback raises a shutdown error after three seconds.

The listener creates a private thread message queue. Windows delivers the one reserved chord to that queue, independent of the foreground application on the same input desktop. The listener uses no keyboard hook, per-key polling, input injection, window inspection or event log. It requests suppression of automatic key repeats. [Microsoft RegisterHotKey documentation](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerhotkey) · [Microsoft WM_HOTKEY documentation](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-hotkey)

## Verify

From the repository root on Windows, leave the panel's optional shortcut disabled and run:

```powershell
.\.glide-venv\Scripts\python.exe -B -m native.stop_key --verify
```

The check registers the chord on a real Windows thread, checks that a second thread receives Win32 error 1409 for the duplicate, posts a test notification to the first thread's own queue and waits for its callback. It closes both listeners and proves that a fresh listener can reserve and release the same chord. An existing reservation by another program causes the check to exit with a registration error. Physical keyboard delivery requires a separate attended press.

On Linux, `python3 -B -m unittest native.test_stop_key` runs the lifecycle, callback, failure and message-filter tests using a fake API.
