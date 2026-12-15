# Native desktop qualification

## Windows UI Automation

Run this offline on an interactive Windows 11 desktop in Windows PowerShell 5.1. Keep the pointer and foreground window steady during the unattended check. The probes use the .NET Framework 4.8 compiler and Windows UI Automation assemblies.

```powershell
powershell.exe -NoProfile -NonInteractive -Mta -File native\qualify_windows.ps1
```

The unattended check builds and starts two disposable WPF processes, each with a non-activating window and identical titles and accessible control names. It invokes a button through UI Automation and verifies the effect through UI Automation and fixture-owned state files. It verifies that the second process retains its initial state. Run the command with `-WinForms` to verify the predispatch refusal and confirm that both WinForms fixtures retain their initial state. The script terminates both processes and removes its temporary directory. The report covers check outcomes only.

The check exercises exact-name discovery, readback, password exclusion, duplicate and disabled controls, a replaced control, an expired selection, a Stop before dispatch, a second same-title window in the selected process, and a terminated process. It verifies that none of the fixture windows report an activation event and compares foreground window and cursor samples before and after the run. The adapter also samples around each dispatch. Changes involving other windows or cursor moves between those samples can still occur.

### Attended foreground value edit

```powershell
powershell.exe -NoProfile -NonInteractive -Mta -File native\qualify_windows_foreground.ps1
```

Click **Approve writing Glide sample 42** in the disposable WinForms fixture. Keep the exact window focused and the pointer steady until it closes. The check verifies that writing the read-only edit is refused and confirms the approved value through UI Automation and the fixture state file.

### Attended mouse takeover

Use a physical mouse on the Windows desktop.

```powershell
powershell.exe -NoProfile -NonInteractive -Mta -File native\qualify_windows_takeover.ps1
```

Click **I consent and will use a physical mouse**. When the fixture shows **Action pending**, move the mouse inside that window within 20 seconds. The foreground window receives local raw mouse messages. The check uses nonzero device-associated relative motion and the operator's attestation. It verifies that the pending UI Automation selection was revoked before dispatch and reads the original target state through UI Automation and the fixture state file. Close the consent window to end the test. The report records check outcomes only. [Microsoft foreground raw input reference](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-input)

### Using the adapter

Compile [windows_uia.cs](windows_uia.cs) and [windows_uia_no_focus.cs](windows_uia_no_focus.cs) together. The trusted host supplies an authorized `Process` and the exact title of a unique top-level window to `Session.Open`. Run the client on one MTA thread in a process separate from the target. `Discover` returns accessible names, roles, enabled state, and available patterns. `Locate` resolves a case-sensitive accessible name and operation-specific role and creates a short-lived, single-use selection. Dispatch re-resolves the selected process, window, control and UI Automation runtime identity. `Stop` revokes a pending selection from any thread. A provider call can complete after it crosses the dispatch point.

A default session permits inspection. Explicit approval for `Mode.Foreground` enables mutation when the exact window is already foreground at session open and dispatch. `SetValue` supports edits and verifies the UI Automation value before returning. `Invoke` supports buttons and requires an app-specific effect check by the caller. Use `ReadValue` to read a named edit control separately.

Initial Windows trials found that the managed client brought both WinForms and WPF targets to the foreground during `SetValue` and brought the WPF target to the foreground during `Invoke`. A separate COM client with `AutoSetFocus` disabled preserved foreground and cursor samples with the WPF fixture. The WinForms button still brought its window to the foreground in the same COM test. `Mode.QualifiedBackground` therefore requires explicit host opt-in for a previously qualified provider, an exact `WPF` framework ID on the selected button, and a matching native UI Automation runtime ID. Background `SetValue` is refused. [Microsoft AutoSetFocus reference](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation2-put_autosetfocus)

The traversal prunes foreign-process subtrees and protected password controls. Hosts should disclose only reviewed control names and values. UI Automation providers can stall or reuse runtime IDs. Use trusted providers and an external deadline for the worker. The probes cover their disposable fixtures. The [selection and confirmation workflow](WINDOWS_WORKFLOW.md) checks same-title isolation. The [Rust supervisor](WINDOWS_SUPERVISOR.md) checks a separate fixture with sampled desktop state. Both ran on Windows with Quartz and Cobalt. Other providers require separate qualification.

## X11 window qualification

This probe opens one disposable Glide window. It reads two colored swatches from that window's XComposite backing pixmap and verifies every sampled pixel. It compares the root and window coordinates on the Arm and takeover clicks, then checks that local takeover, Stop and focus loss each revoke the pending preview. Closing the window finishes the run.

## Run on the Linux desktop

Use Python 3, the X11 and XComposite runtime libraries, `xrandr`, and `loginctl` on an active Xorg desktop. On Debian or Ubuntu the library and RandR packages are `libx11-6`, `libxcomposite1`, and `x11-xserver-utils`. No compiler, Python package install, root access or model is needed.

Open a terminal on the physical Xorg desktop. Only use `--physical` if you can see the attached display and will perform the steps with local input.

```sh
python3 native/qualify_x11.py --physical > native-x11-result.json
```

Keep the entire probe window on an attached display during the run. Follow the instructions inside it.

1. Click **Arm capture preview**, then click a painted swatch to take over.
2. Arm again, then press **Escape** or click **Stop**.
3. Arm again, then switch to another window. Return to the probe and confirm it asks you to close it.
4. Close the probe using the window manager.

The command exits with status 0 after all four checks pass. The JSON contains the output used for each capture, root and local click coordinates, hashes of the verified swatches, interruption reasons, and the close event. A timeout, incomplete run or unsupported setup returns a nonzero status. Use `--timeout SECONDS` to change the default three-minute deadline.

A physical run requires a local Xorg socket and an active, local logind X11 seat. The probe matches an active RandR output to a connected, enabled Linux DRM connector and requires the client window to fit within that output. This deliberately excludes some valid driver and display arrangements, for example drivers that publish different connector names in DRM and RandR. A successful run relies on the operator's physical-console attestation. X11 can deliver simulated input that looks like ordinary device input, and these checks cannot independently verify the monitor or input device.

The probe reads its own window backing store and records only swatch hashes. Its scope is the client window's capture, coordinates and event handling. The run leaves root-window capture, scanout, foreign windows, global physical takeover, high-DPI transformations, and Glide's delivery path for separate qualification. The pending preview is held entirely within this probe.

## Self-test on a disposable X server

Install Xvfb and `xauth` for this check.

```sh
xvfb-run -a -s '-screen 0 1024x768x24 -nolisten tcp' \
  python3 native/qualify_x11.py --self-test
```

The self-test puts sample key and button events into its own client queue, moves the probe window, and checks coordinates against both known positions. It exercises actual Xvfb focus and destroy events and verifies the two different captures. Its successful JSON says `"physical_qualification": false`. Using `--physical` with that same Xvfb server fails before the probe window is created.
