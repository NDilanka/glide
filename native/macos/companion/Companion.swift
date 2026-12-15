import AppKit
import Darwin
import Foundation

private func describe(_ action: [String: Any]) -> String? {
    guard let verb = action["verb"] as? String else { return nil }
    switch verb {
    case "archive", "pin", "download":
        guard let target = action["target"] as? String else { return nil }
        return "\(verb.capitalized) \(target.capitalized)"
    case "write", "pdf", "heading":
        guard let text = action["text"] as? String else { return nil }
        if verb == "heading", let title = action["title"] as? String {
            return "Create a document with heading “\(title)”\n\(text)"
        }
        return (verb == "pdf" ? "Create a PDF" : "Create a document") + "\n" + text
    case "sheet", "chart":
        guard let items = action["items"] as? [[Any]] else { return nil }
        var lines = [verb == "sheet" ? "Create a spreadsheet" : "Create a bar chart"]
        for row in items {
            guard row.count == 2, let label = row[0] as? String, let value = row[1] as? Int else {
                return nil
            }
            lines.append("\(label)  \(value)")
        }
        return lines.joined(separator: "\n")
    default:
        return nil
    }
}

private struct Preview {
    enum Phase { case idle, streaming, ready, reviewed }

    var phase = Phase.idle
    var steps: [String] = []
    private(set) var generation = UUID()

    mutating func clear() {
        phase = .idle
        steps.removeAll()
        generation = UUID()
    }

    mutating func start() -> UUID {
        clear()
        phase = .streaming
        return generation
    }

    mutating func append(_ step: String, index: Int, generation: UUID) -> Bool {
        guard phase == .streaming, generation == self.generation,
              index == steps.count + 1, index <= 4 else { return false }
        steps.append(step)
        return true
    }

    mutating func complete(count: Int, generation: UUID) -> Bool {
        guard phase == .streaming, generation == self.generation,
              count > 0, count == steps.count else { return false }
        phase = .ready
        return true
    }

    mutating func markReviewed() -> Bool {
        guard phase == .ready else { return false }
        phase = .reviewed
        return true
    }
}

private final class Child {
    let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private var inputOpen = true

    init(executable: String, arguments: [String]) {
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
    }

    func start(
        request: Data? = nil,
        event: @escaping @MainActor ([String: Any]?) -> Void,
        exit: @escaping @MainActor (Int32) -> Void
    ) throws {
        try process.run()
        let reader = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [process] in
            var buffer = Data()
            var invalid = false
            while let chunk = try? reader.read(upToCount: 4096), !chunk.isEmpty {
                if invalid { continue }
                buffer.append(chunk)
                while let newline = buffer.firstIndex(of: 10) {
                    let line = buffer.prefix(upTo: newline)
                    buffer.removeSubrange(...newline)
                    guard line.count < 8192,
                          let packet = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else {
                        invalid = true
                        break
                    }
                    DispatchQueue.main.async { event(packet) }
                }
                if buffer.count >= 8192 { invalid = true }
                if invalid { DispatchQueue.main.async { event(nil) } }
            }
            if !invalid && !buffer.isEmpty { DispatchQueue.main.async { event(nil) } }
            process.waitUntilExit()
            let status = process.terminationStatus
            DispatchQueue.main.async { exit(status) }
        }
        if let request = request {
            do { try input.fileHandleForWriting.write(contentsOf: request) }
            catch { closeInput() }
        } else {
            closeInput()
        }
    }

    func closeInput() {
        if inputOpen {
            inputOpen = false
            try? input.fileHandleForWriting.close()
        }
    }
}

@main
@MainActor
struct GlideCompanion {
    static func main() {
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["--self-test"] {
            if let error = selfTestFailure() {
                FileHandle.standardError.write(Data("Preview lifecycle failed: \(error)\n".utf8))
                Darwin.exit(1)
            }
            print("Preview lifecycle passed.")
            return
        }
        guard (4...5).contains(args.count), args.allSatisfy({ $0.hasPrefix("/") }) else {
            FileHandle.standardError.write(Data(
                "Usage: GlideCompanion /runtime /python /planner-python /model.gguf [/capture-python]\n".utf8
            ))
            Darwin.exit(2)
        }

        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let controller = Companion(args: args)
        app.delegate = controller
        app.run()
        withExtendedLifetime(controller) {}
    }

    private static func selfTestFailure() -> String? {
        var preview = Preview()
        let first = preview.start()
        guard preview.append("Archive Atlas", index: 1, generation: first),
              !preview.append("Duplicate", index: 1, generation: first),
              !preview.complete(count: 2, generation: first), !preview.markReviewed() else {
            return "invalid streaming transition"
        }
        preview.clear()
        guard preview.phase == .idle, preview.steps.isEmpty else { return "preview survived withdrawal" }

        let second = preview.start()
        guard !preview.append("Archive Atlas", index: 1, generation: first),
              !preview.complete(count: 1, generation: first),
              preview.append("Pin Fern", index: 1, generation: second),
              preview.complete(count: 1, generation: second) else {
            return "invalid transition after restarting"
        }
        guard preview.steps == ["Pin Fern"], preview.phase == .ready,
              preview.markReviewed(), preview.phase == .reviewed, !preview.markReviewed() else {
            return "invalid review transition"
        }
        return nil
    }
}

@MainActor
private final class Companion: NSObject, NSApplicationDelegate, NSWindowDelegate, NSTextFieldDelegate {
    private let args: [String]
    private let panel = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 550, height: 400),
        styleMask: [.titled, .closable, .resizable],
        backing: .buffered,
        defer: false
    )
    private var item: NSStatusItem!
    private let request = NSTextField(string: "")
    private let output = NSTextView()
    private let status = NSTextField(wrappingLabelWithString: "Enter a workflow to preview.")
    private let readerStatus = NSTextField(wrappingLabelWithString: "")
    private let previewButton = NSButton(title: "Preview", target: nil, action: nil)
    private let reviewButton = NSButton(title: "Mark Reviewed", target: nil, action: nil)
    private let readerButton = NSButton(title: "Open Window Reader", target: nil, action: nil)
    private var preview = Preview()
    private var planner: Child?
    private var reader: Child?
    private var quitting = false

    init(args: [String]) {
        self.args = args
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.title = "Glide"
        let menu = NSMenu()
        menu.addItem(menuItem("Open Glide", #selector(openPanel)))
        menu.addItem(menuItem("Stop Preview", #selector(stopPreview)))
        menu.addItem(.separator())
        menu.addItem(menuItem("Quit Glide", #selector(quit), key: "q"))
        item.menu = menu

        panel.title = "Glide Workflow Preview"
        panel.minSize = NSSize(width: 460, height: 360)
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        request.delegate = self
        request.target = self
        request.action = #selector(startPreview)
        request.placeholderString = "Archive Atlas, then pin Fern"
        request.setAccessibilityLabel("Workflow request")
        output.isEditable = false
        output.isRichText = false
        output.font = .systemFont(ofSize: NSFont.systemFontSize)
        output.textContainerInset = NSSize(width: 9, height: 9)
        output.isVerticallyResizable = true
        output.autoresizingMask = [.width]
        output.textContainer?.widthTracksTextView = true
        output.setAccessibilityLabel("Proposed steps")
        let scroll = NSScrollView()
        scroll.documentView = output
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 150).isActive = true

        previewButton.target = self
        previewButton.action = #selector(startPreview)
        previewButton.keyEquivalent = "\r"
        reviewButton.target = self
        reviewButton.action = #selector(review)
        readerButton.target = self
        readerButton.action = #selector(openReader)
        let stop = NSButton(title: "Stop Preview", target: self, action: #selector(stopPreview))
        let buttons = NSStackView(views: [previewButton, stop, reviewButton])
        let content = NSStackView(views: [
            NSTextField(labelWithString: "Workflow request"), request, buttons, status, scroll
        ])
        if args.count == 5 {
            content.addArrangedSubview(readerButton)
            content.addArrangedSubview(readerStatus)
        }
        content.orientation = .vertical
        content.alignment = .leading
        content.spacing = 10
        content.translatesAutoresizingMaskIntoConstraints = false
        if let host = panel.contentView {
            host.addSubview(content)
            NSLayoutConstraint.activate([
                content.leadingAnchor.constraint(equalTo: host.leadingAnchor, constant: 18),
                content.trailingAnchor.constraint(equalTo: host.trailingAnchor, constant: -18),
                content.topAnchor.constraint(equalTo: host.topAnchor, constant: 18),
                content.bottomAnchor.constraint(equalTo: host.bottomAnchor, constant: -18),
                request.widthAnchor.constraint(equalTo: content.widthAnchor),
                scroll.widthAnchor.constraint(equalTo: content.widthAnchor),
                status.widthAnchor.constraint(equalTo: content.widthAnchor),
            ])
            if args.count == 5 {
                readerStatus.widthAnchor.constraint(equalTo: content.widthAnchor).isActive = true
            }
        }
        panel.center()
        refresh()
        openPanel()
    }

    private func menuItem(_ title: String, _ action: Selector, key: String = "") -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: action, keyEquivalent: key)
        entry.target = self
        return entry
    }

    @objc private func openPanel() {
        panel.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func quit() { NSApp.terminate(nil) }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard planner != nil || reader != nil else { return .terminateNow }
        quitting = true
        clear("Closing local sessions…")
        if let reader = reader, reader.process.isRunning { reader.process.interrupt() }
        return .terminateLater
    }

    private func finishQuit() {
        if quitting && planner == nil && reader == nil { NSApp.reply(toApplicationShouldTerminate: true) }
    }

    func windowWillClose(_ notification: Notification) {
        if preview.phase != .idle { clear("Preview withdrawn when the window closed.") }
    }

    func controlTextDidChange(_ notification: Notification) {
        if preview.phase != .idle {
            clear("Request changed. Preview it again.")
        } else {
            refresh()
        }
    }

    private func clear(_ message: String) {
        preview.clear()
        planner?.closeInput()
        status.stringValue = message
        refresh()
    }

    private func refresh() {
        previewButton.isEnabled = !quitting && planner == nil
            && !requestText.isEmpty
        reviewButton.isEnabled = !quitting && preview.phase == .ready
        readerButton.isEnabled = !quitting && reader == nil
        let rendered = preview.steps.enumerated().map { index, step in
            "\(index + 1). \(step)"
        }.joined(separator: "\n\n")
        if output.string != rendered { output.string = rendered }
    }

    private var requestText: String {
        (request.currentEditor()?.string ?? request.stringValue)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    @objc private func startPreview() {
        guard planner == nil, !quitting else { return }
        let text = requestText
        guard !text.isEmpty, text.unicodeScalars.count <= 640,
              !text.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }),
              var frame = try? JSONEncoder().encode(text) else {
            clear("Enter up to 640 characters on one line.")
            return
        }
        frame.append(10)
        let generation = preview.start()
        let child = Child(executable: args[1], arguments: [
            "-I", "-B", args[0] + "/native/macos/companion/plan.py", args[2], args[3]
        ])
        planner = child
        status.stringValue = "Starting the local planner…"
        do {
            try child.start(request: frame, event: { [weak self] packet in
                self?.receive(packet, generation: generation)
            }, exit: { [weak self] _ in
                guard let self = self else { return }
                if self.preview.generation == generation && self.preview.phase == .streaming {
                    self.clear("The local planner ended before completing the preview.")
                }
                self.planner = nil
                self.refresh()
                self.finishQuit()
            })
            refresh()
        } catch {
            planner = nil
            clear("Could not start Python. Check the configured interpreter.")
        }
    }

    private func receive(_ packet: [String: Any]?, generation: UUID) {
        guard generation == preview.generation else { return }
        guard preview.phase == .streaming, let packet = packet,
              let kind = packet["event"] as? String else {
            clear("The local planner sent an invalid preview.")
            return
        }
        switch kind {
        case "queued":
            status.stringValue = "Queued…"
        case "started":
            status.stringValue = "Preparing a preview…"
        case "proposal":
            guard let action = packet["action"] as? [String: Any], let step = describe(action),
                  let index = packet["index"] as? Int, preview.append(step, index: index, generation: generation) else {
                clear("The local planner sent an invalid step.")
                return
            }
            status.stringValue = "Receiving steps…"
        case "complete":
            guard let count = packet["count"] as? Int, preview.complete(count: count, generation: generation) else {
                clear("The local planner sent an incomplete preview.")
                return
            }
            status.stringValue = "Preview ready for review."
        case "clarify":
            clear("Clarify the request and preview it again. " + (packet["reason"] as? String ?? ""))
        case "cancelled":
            clear("Preview stopped.")
        case "failed":
            clear(packet["reason"] as? String ?? "The local planner could not preview this request.")
        default:
            clear("The local planner sent an unknown event.")
        }
        refresh()
    }

    @objc private func stopPreview() { clear("Preview stopped.") }

    @objc private func review() {
        guard preview.markReviewed() else { return }
        status.stringValue = "Reviewed locally. This window only previews workflows."
        refresh()
    }

    @objc private func openReader() {
        guard reader == nil, args.count == 5, !quitting else { return }
        let fixture = args[0] + "/native/macos/.build/GlideWindowCapture.app/Contents/MacOS/GlideWindowCapture"
        guard FileManager.default.isExecutableFile(atPath: fixture) else {
            readerStatus.stringValue = "Build the Window Reader fixture first."
            return
        }
        let child = Child(executable: args[4], arguments: [
            "-I", "-B", args[0] + "/native/macos/ask.py", "--native", fixture
        ])
        reader = child
        readerStatus.stringValue = "Select Read once in the fixture to read the swatch."
        do {
            try child.start(event: { [weak self] packet in
                guard let color = packet?["answer"] as? String,
                      ["blue", "orange", "uncertain"].contains(color) else { return }
                self?.readerStatus.stringValue = color == "uncertain"
                    ? "Swatch color uncertain." : "The swatch is \(color)."
            }, exit: { [weak self] code in
                guard let self = self else { return }
                self.reader = nil
                self.readerStatus.stringValue = code == 0
                    ? "Window Reader closed." : "Window Reader ended. Check its setup and permission."
                self.refresh()
                self.finishQuit()
            })
            refresh()
        } catch {
            reader = nil
            readerStatus.stringValue = "Could not start the Window Reader interpreter."
            refresh()
        }
    }
}
