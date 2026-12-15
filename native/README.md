# Native X11 window qualification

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
