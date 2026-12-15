#!/bin/sh
set -eu
cd "$(dirname "$0")"

if [ "$(uname -s)" != Darwin ]; then
    printf 'The AppKit companion must be built on a Mac with Xcode Command Line Tools.\n' >&2
    exit 1
fi

app=.build/GlideCompanion.app
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/Info.plist"
xcrun swiftc -swift-version 5 -parse-as-library -target "$(uname -m)-apple-macos14.2" \
    Companion.swift -framework AppKit -o "$app/Contents/MacOS/GlideCompanion"
codesign --force --sign - "$app"
