import AppKit
import CoreGraphics
import Darwin
import Foundation
import ScreenCaptureKit

private func screenshotConfiguration(width: Int, height: Int) -> SCStreamConfiguration {
    let config = SCStreamConfiguration()
    config.width = width
    config.height = height
    config.showsCursor = false
    config.capturesAudio = false
    config.colorSpaceName = CGColorSpace.sRGB
    config.includeChildWindows = false
    config.ignoreShadowsSingleWindow = true
    return config
}

@main
@MainActor
struct CaptureProbe {
    static func main() {
        let args = CommandLine.arguments
        if Array(args.dropFirst()) == ["--self-test"] {
            let config = screenshotConfiguration(width: 480, height: 328)
            guard config.width == 480, config.height == 328, !config.showsCursor,
                  !config.capturesAudio, !config.includeChildWindows, config.ignoreShadowsSingleWindow,
                  CFEqual(config.colorSpaceName, CGColorSpace.sRGB) else {
                FileHandle.standardError.write(Data("Window capture configuration failed.\n".utf8))
                Darwin.exit(1)
            }
            print("Window capture configuration passed.")
            return
        }
        guard args.count == 3, args[1] == "--fixture",
              UUID(uuidString: args[2]) != nil, isatty(STDOUT_FILENO) == 0 else { return }
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let fixture = Fixture(nonce: args[2])
        app.delegate = fixture
        app.run()
        withExtendedLifetime(fixture) {}
    }
}

enum CaptureError: Error { case denied }

@MainActor
final class Fixture: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let nonce: String
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 300),
                          styleMask: [.titled, .closable], backing: .buffered, defer: false)
    let swatch = NSView()
    let status = NSTextField(wrappingLabelWithString: "Read once shares this test window with the local reader.")
    var paused = false
    var running = false
    var bound = false
    var blue = true
    var serial = 0
    var selectedNumber = 0
    var localMonitor: Any?

    init(nonce: String) { self.nonce = nonce; super.init() }

    var target: [String: Any] {
        ["nonce": nonce, "pid": Int(ProcessInfo.processInfo.processIdentifier), "window": selectedNumber]
    }

    func send(_ op: String, _ fields: [String: Any] = [:]) {
        var event = fields
        event["op"] = op
        event["target"] = target
        guard let data = try? JSONSerialization.data(withJSONObject: event) else { return }
        var line = data
        line.append(10)
        FileHandle.standardOutput.write(line)
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        window.title = "Glide test " + nonce
        window.isReleasedWhenClosed = false
        window.delegate = self
        let content = window.contentView!
        swatch.frame = NSRect(x: 60, y: 115, width: 360, height: 110)
        swatch.wantsLayer = true
        paint()
        content.addSubview(swatch)
        status.frame = NSRect(x: 16, y: 239, width: 448, height: 49)
        content.addSubview(status)
        func button(_ title: String, _ action: Selector, _ x: Int, _ y: Int, _ w: Int) {
            let b = NSButton(title: title, target: self, action: action)
            b.frame = NSRect(x: CGFloat(x), y: CGFloat(y), width: CGFloat(w), height: 32)
            content.addSubview(b)
        }
        button("Read once", #selector(readOnce), 12, 63, 106)
        button("Change color", #selector(changeColor), 120, 63, 130)
        button("Stop", #selector(stopRead), 255, 63, 85)
        button("Resume", #selector(resumeRead), 344, 63, 100)
        button("Request Screen Recording permission", #selector(permission), 12, 19, 330)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        selectedNumber = window.windowNumber
        window.acceptsMouseMovedEvents = true
        localMonitor = NSEvent.addLocalMonitorForEvents(
            matching: [.mouseMoved, .leftMouseDown, .rightMouseDown, .leftMouseDragged,
                       .rightMouseDragged, .keyDown, .scrollWheel]
        ) { [weak self] event in
            if let self = self, self.running, event.window === self.window { self.stopRead() }
            return event
        }
        bound = true
        send("bind")
    }

    func paint() {
        swatch.layer?.backgroundColor = (blue
            ? NSColor(srgbRed: 0.1, green: 0.3, blue: 0.88, alpha: 1)
            : NSColor(srgbRed: 0.92, green: 0.4, blue: 0.08, alpha: 1)).cgColor
    }

    @objc func permission() {
        if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }
        status.stringValue = "Check Screen Recording permission, then select Read once."
    }

    @objc func changeColor() {
        if running { stopRead() }
        blue.toggle()
        paint()
    }

    @objc func stopRead() {
        guard !paused else { return }
        serial += 1
        paused = true
        if bound { send("stop") }
        status.stringValue = "Stopped. Select Resume, then Read once."
    }

    @objc func resumeRead() {
        guard paused else { return }
        guard !running else {
            status.stringValue = "Waiting for the interrupted capture to finish. Select Resume again."
            return
        }
        paused = false
        send("resume")
        status.stringValue = "Ready. Select Read once to share one frame."
    }

    func windowDidMove(_ n: Notification) { if running { stopRead() } }
    func windowDidResize(_ n: Notification) { if running { stopRead() } }
    func windowDidResignKey(_ n: Notification) { if running { stopRead() } }
    func windowWillClose(_ n: Notification) {
        if let localMonitor = localMonitor { NSEvent.removeMonitor(localMonitor) }
        stopRead()
        NSApp.terminate(nil)
    }

    func eligible() -> Bool {
        !paused && window.windowNumber == selectedNumber && window.isKeyWindow && window.isVisible && !window.isMiniaturized &&
            window.occlusionState.contains(.visible) && CGPreflightScreenCaptureAccess()
    }

    func resolve() async throws -> (SCWindow, [Double]) {
        guard eligible() else { throw CaptureError.denied }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        let id = CGWindowID(window.windowNumber)
        let matches = content.windows.filter {
            $0.windowID == id && $0.owningApplication?.processID == ProcessInfo.processInfo.processIdentifier &&
            $0.isOnScreen && $0.title == window.title && $0.windowLayer == 0
        }
        guard eligible(), matches.count == 1 else { throw CaptureError.denied }
        let selected = matches[0]
        let rect = selected.frame
        let filter = SCContentFilter(desktopIndependentWindow: selected)
        let geometry = [Double(rect.minX), Double(rect.minY), Double(rect.width),
                        Double(rect.height), Double(filter.pointPixelScale)]
        guard geometry.allSatisfy({ $0.isFinite }), rect.width == 480,
              rect.height >= 300, rect.height <= 400 else { throw CaptureError.denied }
        return (selected, geometry)
    }

    @objc func readOnce() {
        guard !paused, !running else { return }
        guard eligible() else {
            status.stringValue = "Select this window and grant Screen Recording permission before reading."
            return
        }
        running = true
        serial += 1
        let id = serial
        let started = DispatchTime.now().uptimeNanoseconds
        Task { @MainActor in
            defer { running = false }
            do {
                let (selected, geometry) = try await resolve()
                guard running, serial == id else { return }
                send("begin", ["id": id, "started_ns": started, "geometry": geometry, "permitted": true, "visible": true])
                let config = screenshotConfiguration(width: Int(geometry[2]), height: Int(geometry[3]))
                let filter = SCContentFilter(desktopIndependentWindow: selected)
                guard eligible(), DispatchTime.now().uptimeNanoseconds - started < 5_000_000_000 else {
                    throw CaptureError.denied
                }
                let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
                let (_, after) = try await resolve()
                guard running, serial == id else { return }
                guard after == geometry, image.width == config.width, image.height == config.height,
                      let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]),
                      png.count <= 1_000_000, eligible(), DispatchTime.now().uptimeNanoseconds - started < 5_000_000_000 else { throw CaptureError.denied }
                send("frame", ["id": id, "started_ns": started, "geometry": after, "permitted": true, "visible": true,
                               "png": png.base64EncodedString()])
                status.stringValue = "Frame sent. See the local reader for the color answer."
            } catch {
                if serial == id { stopRead(); status.stringValue = "Frame discarded. Check permission and resume." }
            }
        }
    }
}
