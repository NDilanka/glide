# Read one selected macOS test window

The AppKit fixture lets a person select **Read once** to answer “What color is the status swatch?” from the captured pixels. Launching the fixture shares no images. The Python reader prints the answer and normalized dimensions. Captured bytes travel through a private subprocess pipe, remain in memory, and are discarded after each answer.

## Build and try on a Mac

Use macOS 14.2 or later, Xcode Command Line Tools with the macOS 14.2+ SDK, Python 3.10+ and Pillow. Build once in a stable checkout so the permission prompt can identify the same locally signed application.

```sh
python3 -m venv .venv-mac-capture
.venv-mac-capture/bin/python -m pip install Pillow
sh native/macos/build.sh
.venv-mac-capture/bin/python native/macos/ask.py \
  --native native/macos/.build/GlideWindowCapture.app/Contents/MacOS/GlideWindowCapture
```

1. Leave Screen Recording access disabled and select **Read once**. Expect a permission message in the fixture and no terminal answer.
2. Select **Request Screen Recording permission**. Follow macOS's prompt. If macOS asks for a relaunch, close the fixture and rerun the reader. Confirm that the app requesting access is the build you just launched.
3. With the fixture visible and selected, keep the pointer still and select **Read once**. Expect one `blue` answer. Select **Change color**, then **Read once**. Expect `orange`. Confirm the reported size corresponds to the window in logical points on a Retina display.
4. Select **Stop**, then **Read once**. Expect no new answer. **Resume** permits a new explicit read. During a pending read, pointer/key activity inside the fixture, moving or resizing it, or losing key-window focus discards that pending frame. If reading already finished, its answer has already been delivered.
5. Revoke Screen Recording permission in System Settings and try a fresh read, relaunching if macOS requests it. Expect no new answer. Closing the fixture ends the reader.

## Capture and normalization

The native filter receives only the fixture's own visible key window. Selection is bound to the actual child PID, window number and a unique title generated from a per-launch nonce. The adapter asks ScreenCaptureKit for on-screen metadata and matches the full identity before and after the screenshot. It preflights permission around both lookups and at delivery. The filter excludes child windows and window shadows. The stream requests sRGB and omits the cursor and audio. The fixture requests the OS permission only after an explicit button press. [Apple screenshot API](https://developer.apple.com/documentation/screencapturekit/scscreenshotmanager/captureimage(contentfilter:configuration:completionhandler:)) · [Single-window filter](https://developer.apple.com/documentation/screencapturekit/sccontentfilter/init(desktopindependentwindow:)) · [Permission preflight](https://developer.apple.com/documentation/coregraphics/cgpreflightscreencaptureaccess())

`ask.Session.receive` binds each one-use frame to a pending observation. It checks identity, permission, visibility, matching before/after geometry, a five-second budget and decoded image size. The returned `WindowFrame` contains top-first RGB bytes, logical origin, width, height and source display scale. It requests one output pixel per logical point, so the top-left-normalized position `(x,y)` addresses RGB offset `3*(y*width+x)` on both standard and Retina displays. The color question samples an interior patch and can answer `uncertain`.

The implementation covers a manual read of a synthetic window. The R01 continuous-observation path, R03 Accessibility-authorized input and R18 desktop-wide physical takeover need separate qualification. The fixture observes local input only while a read is pending and sends no input events. Apple can deem a partially covered window visible. The capture represents that window's content, including regions another window may overlap.

## Automated checks

Run **macOS native smoke tests** from the repository's Actions tab once the workflow is on the default branch. The runner builds and verifies the signatures of both app bundles, runs their native self-tests, and runs the Python capture protocol and planner bridge tests. The native capture self-test checks the screenshot settings before launching AppKit or requesting capture permission.

To run the capture protocol checks on Linux or macOS, use a Python environment with Pillow. The tests run the production protocol consumer with synthetic image bytes and a controllable clock.

```sh
python -B -m unittest discover -s native/macos -p test_protocol.py -v
```

The tests exercise color and geometry normalization, wrong process/window/nonce, moved or rescaled geometry, permission loss, hidden windows, Stop, explicit resume, replay, expiry and image dimensions. On a Mac, run the fixture self-test after building it.

```sh
native/macos/.build/GlideWindowCapture.app/Contents/MacOS/GlideWindowCapture --self-test
```

Use the attended procedure above to check the native window, capture permission and actual pixel capture.

## Attended matched browser trial on a Mac

Open [the offline browser task](../../eval/matched/task.html) in Chromium or Edge. The [protocol](../../eval/matched/README.md) covers a timed appearance, visible relocation and operator cancellation with outside-field, late and repeated input recorded. Use the same device, browser, cases and seeds for both products and retain each exported receipt. Run `python -B -m eval.matched --verify --output matched-macos.json` from the runtime root to exercise the offline fixture and screenshot-based Glide motion adapter. The attended procedure tests the product interfaces. macOS capture permission, Accessibility input, physical takeover, and any Skydive comparison still need an attended Mac with the appropriate access.
