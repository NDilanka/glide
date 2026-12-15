# Follow-up measurements · December 15, 2026

The launch remains on hold. Earlier [Windows qualification](../duplex/README.md) is preserved separately. Run `python -B -S eval/audit_field.py` from the runtime directory to check the stored results and replay the final Notes traces. The audit checks consistency. It does not start a device or establish accuracy on future trials.

## Speech and interruption

The [Freefall review](../../voice/FREEFALL.md) describes which events stop playback and which stop a task. The [offline probe](freefall-probe.json) used Freefall's Python handlers and scripted provider events with a pending task.

| Test | Result | Interpretation |
| --- | --- | --- |
| [Attended Windows microphone](codeword-attended-windows.json) | 0/2 “red panda” interruptions | Eight gaps on the first trial. A separate Edge model check overlapped the test. The second had zero gaps and an unconfirmed phrase. The third trial did not run. No speech audio or transcript was retained. |
| [Windows synthetic speech](codeword-windows.json) | 4/4 codewords and 0/28 false stops | The SAPI voice passed. Other voices [missed all four stress cases](../../voice/CODEWORD.md). Do not rely on voice as the sole Stop mechanism. |
| [Windows simulated processing stall](capture-windows.json) | Four software queue gaps before the change, one after it | A 1.2 s stall at 44.1 kHz preceded the test phrase. Both runs stopped on later speech. The [capture diagnostics](../../voice/CAPTURE.md) distinguish software and device errors on future runs. |
| [Windows](yield-windows.json) and [Linux](yield-linux.json) simulated speech over a reply | 15/15 playback interruptions per platform, 1/6 false silences, zero job stops | The same fixtures ran on both hosts. A changing echo path alone triggered a false silence. No recognition words were supplied. The physical speaker and microphone have not been tested with this change. |

Run `python -m voice.check_yield` with the voice dependencies and `python -m unittest voice.test_yield` for a device-free output check. The latter runs the speaker callback with a simulated device. It checks that the default mode reduces volume and the opt-in mode zeroes the next buffer and aborts the stream. Hardware may already have queued samples.

## Application and conversation tests

- **Notes simulator** · The first [Linux run](notes-linux-first.json) with a more permissive grammar failed three scenarios by proposing the Pin control too early. The revised grammar constrains the route and leaves the note title to the local GGUF. The independent approval check still applies. [Linux](notes-linux.json) and [Windows](notes-windows.json) each passed four scenarios covering Fern, Quartz, a mismatched target and cancellation. [Custom Coral request](notes-linux-custom.json) · [Replay instructions](../../streaming/README.md)
- **Local web app** · The first Windows attempt refused a valid Mulberry selection without making that change. Constraining menu options to an explicitly named value fixed the case. The [Windows](web-windows.json) and [Linux](web-linux.json) checks cover reviewed clicks, selections, text entry, rejection and cancellation in an offline copy. Linux also exercised an installed Xpra form. [Scope and reproduction](../../native/web_control/README.md)
- **Live conversation** · [Windows](realtime-windows.json) and [Linux](realtime-linux.json) verified the exact approved image and question, discarded and stale previews, streamed text, cancellation and return to local review against a scripted loopback server. [Hosted mode](../../duplex/SESSION.md) remains unverified.
- **Launcher** · All six panels passed the automated [Windows](launcher-windows.json) and [Linux](launcher-linux.json) checks with generated input. Native macOS execution, arbitrary desktop workflows and direct comparisons with Skydive remain open.
