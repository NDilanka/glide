#!/bin/sh
set -eu
cd "$(dirname "$0")"
app=.build/GlideWindowCapture.app
mkdir -p "$app/Contents/MacOS"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>GlideWindowCapture</string>
<key>CFBundleIdentifier</key><string>dev.glide.WindowCaptureFixture</string>
<key>CFBundleName</key><string>Glide Window Capture</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.2</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
xcrun swiftc -swift-version 5 -parse-as-library -target "$(uname -m)-apple-macos14.2" \
  CaptureProbe.swift -framework AppKit -framework ScreenCaptureKit \
  -o "$app/Contents/MacOS/GlideWindowCapture"
codesign --force --sign - "$app"
