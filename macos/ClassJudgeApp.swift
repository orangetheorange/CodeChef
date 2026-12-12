// ClassJudge.app - native macOS front end for the ClassJudge server.
//
// Starts the bundled Python server (Contents/Resources/app) with the system
// /usr/bin/python3, shows its status, student addresses and log, and embeds the
// teacher dashboard in a WKWebView. Built by scripts/build_release.sh.

import AppKit
import WebKit

let appName = "ClassJudge"

final class ServerController {
    enum State { case stopped, starting, running }

    private(set) var state: State = .stopped { didSet { onChange?() } }
    private(set) var studentURLs: [String] = []
    private(set) var dashboardURL: URL?
    var onChange: (() -> Void)?
    var onLog: ((String) -> Void)?

    private var process: Process?
    private var buffer = ""
    private var stopping = false

    let resourceDir: URL = Bundle.main.resourceURL!.appendingPathComponent("app")
    let dataDir: URL = {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        return base.appendingPathComponent(appName, isDirectory: true)
    }()

    var port: Int {
        get { let p = UserDefaults.standard.integer(forKey: "port"); return p > 0 ? p : 8443 }
        set { UserDefaults.standard.set(newValue, forKey: "port") }
    }
    var https: Bool {
        get { UserDefaults.standard.object(forKey: "https") as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: "https") }
    }

    static func commandLineToolsInstalled() -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        p.arguments = ["-p"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return false }
        p.waitUntilExit()
        return p.terminationStatus == 0
    }

    func start() {
        guard process == nil else { return }
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-u", "-m", "classjudge", "--data", dataDir.path, "--no-browser",
                       "--port", String(port), https ? "--https" : "--http"]
        p.currentDirectoryURL = resourceDir
        var env = ProcessInfo.processInfo.environment
        env["PYTHONDONTWRITEBYTECODE"] = "1"   // never write into the signed bundle
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = resourceDir.path
        env["CLASSJUDGE_GUI"] = "1"
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.standardInput = FileHandle.nullDevice
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.consume(text) }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                pipe.fileHandleForReading.readabilityHandler = nil
                guard let self = self else { return }
                if !self.stopping && proc.terminationStatus != 0 {
                    self.onLog?("\n[server exited with status \(proc.terminationStatus)]\n")
                }
                self.process = nil
                self.stopping = false
                self.studentURLs = []
                self.dashboardURL = nil
                self.state = .stopped
            }
        }
        studentURLs = []
        dashboardURL = nil
        state = .starting
        onLog?("Starting ClassJudge on port \(port)…\n")
        do {
            try p.run()
            process = p
        } catch {
            onLog?("Could not start /usr/bin/python3: \(error.localizedDescription)\n")
            state = .stopped
        }
    }

    func stop(wait: Bool = false) {
        guard let p = process else { return }
        stopping = true
        p.terminate()  // SIGTERM: the server shuts down cleanly
        if wait {
            let deadline = Date().addingTimeInterval(5)
            while p.isRunning && Date() < deadline { usleep(50_000) }
            if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        }
    }

    private func consume(_ text: String) {
        onLog?(text)
        buffer += text
        while let nl = buffer.firstIndex(of: "\n") {
            let line = String(buffer[..<nl])
            buffer = String(buffer[buffer.index(after: nl)...])
            parse(line)
        }
    }

    private func parse(_ line: String) {
        let t = line.trimmingCharacters(in: .whitespaces)
        if t.hasPrefix("Teacher dashboard:") {
            let s = t.replacingOccurrences(of: "Teacher dashboard:", with: "").trimmingCharacters(in: .whitespaces)
            dashboardURL = URL(string: s)
            state = .running
        } else if line.hasPrefix("     ") && (t.hasPrefix("http://") || t.hasPrefix("https://")) {
            studentURLs.append(t)
            onChange?()
        }
    }
}

// MARK: - Web view delegate (self-signed certificate, dialogs, downloads, uploads)

final class DashboardDelegate: NSObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    weak var window: NSWindow?

    func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let host = challenge.protectionSpace.host
        if challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
           host == "localhost" || host == "127.0.0.1", let trust = challenge.protectionSpace.serverTrust {
            completionHandler(.useCredential, URLCredential(trust: trust))  // our own self-signed server
        } else {
            completionHandler(.performDefaultHandling, nil)
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload { decisionHandler(.download); return }
        if let url = navigationAction.request.url, let host = url.host,
           host != "localhost" && host != "127.0.0.1", navigationAction.navigationType == .linkActivated {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let r = navigationResponse.response as? HTTPURLResponse,
           (r.value(forHTTPHeaderField: "Content-Disposition") ?? "").contains("attachment") || !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.begin { r in
            guard r == .OK, let url = panel.url else { completionHandler(nil); return }
            try? FileManager.default.removeItem(at: url)
            completionHandler(url)
        }
    }

    // links with target=_blank
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.begin { r in completionHandler(r == .OK ? panel.urls : nil) }
    }
}

// MARK: - Main window

final class MainWindowController: NSWindowController, NSWindowDelegate {
    let server: ServerController
    let tabs = NSTabView()
    let statusDot = NSView()
    let statusLabel = NSTextField(labelWithString: "Stopped")
    let startButton = NSButton(title: "Start Server", target: nil, action: nil)
    let portField = NSTextField(string: "")
    let httpsCheck = NSButton(checkboxWithTitle: "HTTPS (recommended)", target: nil, action: nil)
    let urlStack = NSStackView()
    let logView = NSTextView()
    let webView: WKWebView
    let webDelegate = DashboardDelegate()
    var dashboardLoadedFor: URL?
    var openedStartTab = false

    init(server: ServerController) {
        self.server = server
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        webView = WKWebView(frame: .zero, configuration: cfg)
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 780),
                         styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        w.title = appName
        w.minSize = NSSize(width: 820, height: 560)
        w.setFrameAutosaveName("MainWindow")
        super.init(window: w)
        w.delegate = self
        webDelegate.window = w
        webView.navigationDelegate = webDelegate
        webView.uiDelegate = webDelegate
        build()
        server.onChange = { [weak self] in self?.refresh() }
        server.onLog = { [weak self] s in self?.appendLog(s) }
        refresh()
    }

    required init?(coder: NSCoder) { fatalError() }

    private func label(_ s: String, bold: Bool = false, size: CGFloat = 13, color: NSColor = .labelColor) -> NSTextField {
        let l = NSTextField(labelWithString: s)
        l.font = bold ? .boldSystemFont(ofSize: size) : .systemFont(ofSize: size)
        l.textColor = color
        return l
    }

    private func build() {
        // ---------- Server tab ----------
        statusDot.wantsLayer = true
        statusDot.layer?.cornerRadius = 6
        statusDot.translatesAutoresizingMaskIntoConstraints = false
        statusDot.widthAnchor.constraint(equalToConstant: 12).isActive = true
        statusDot.heightAnchor.constraint(equalToConstant: 12).isActive = true
        statusLabel.font = .boldSystemFont(ofSize: 18)
        startButton.target = self
        startButton.action = #selector(toggleServer)
        startButton.bezelStyle = .rounded
        startButton.controlSize = .large
        startButton.keyEquivalent = "\r"

        let statusRow = NSStackView(views: [statusDot, statusLabel, NSView(), startButton])
        statusRow.spacing = 10
        statusRow.alignment = .centerY

        portField.stringValue = String(server.port)
        portField.widthAnchor.constraint(equalToConstant: 80).isActive = true
        httpsCheck.state = server.https ? .on : .off
        let settingsRow = NSStackView(views: [label("Port"), portField, httpsCheck, NSView(),
                                              label("Changes apply when the server starts.", size: 11, color: .secondaryLabelColor)])
        settingsRow.spacing = 8

        urlStack.orientation = .vertical
        urlStack.alignment = .leading
        urlStack.spacing = 4

        let openDash = NSButton(title: "Open Dashboard in Browser", target: self, action: #selector(openInBrowser))
        let openStudent = NSButton(title: "Open Student Page", target: self, action: #selector(openStudentPage))
        let openData = NSButton(title: "Show Data Folder", target: self, action: #selector(openDataFolder))
        let buttons = NSStackView(views: [openDash, openStudent, openData, NSView()])
        buttons.spacing = 8

        logView.isEditable = false
        logView.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
        logView.textContainerInset = NSSize(width: 6, height: 6)
        logView.isVerticallyResizable = true
        logView.autoresizingMask = [.width]
        let logScroll = NSScrollView()
        logScroll.documentView = logView
        logScroll.hasVerticalScroller = true
        logScroll.borderType = .bezelBorder
        logScroll.translatesAutoresizingMaskIntoConstraints = false
        logScroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 160).isActive = true

        let hint = label("Students on the same Wi-Fi open one of these addresses. Click to copy. "
                         + "With HTTPS their browser shows a certificate warning once: choose Advanced → Proceed.",
                         size: 12, color: .secondaryLabelColor)
        hint.lineBreakMode = .byWordWrapping
        hint.maximumNumberOfLines = 0
        hint.preferredMaxLayoutWidth = 900

        let col = NSStackView(views: [statusRow, settingsRow, separator(), label("Student addresses", bold: true),
                                      hint, urlStack, buttons, separator(), label("Server log", bold: true), logScroll])
        col.orientation = .vertical
        col.alignment = .leading
        col.spacing = 12
        col.edgeInsets = NSEdgeInsets(top: 20, left: 24, bottom: 20, right: 24)
        for v in [statusRow, settingsRow, buttons, logScroll] {
            v.translatesAutoresizingMaskIntoConstraints = false
            v.widthAnchor.constraint(equalTo: col.widthAnchor, constant: -48).isActive = true
        }
        col.setHuggingPriority(.defaultLow, for: .vertical)
        logScroll.setContentHuggingPriority(.defaultLow, for: .vertical)

        let serverItem = NSTabViewItem(identifier: "server")
        serverItem.label = "Server"
        serverItem.view = col

        // ---------- Dashboard tab ----------
        let dashItem = NSTabViewItem(identifier: "dashboard")
        dashItem.label = "Teacher Dashboard"
        dashItem.view = webView

        tabs.addTabViewItem(serverItem)
        tabs.addTabViewItem(dashItem)
        tabs.delegate = self
        window?.contentView = tabs
    }

    private func separator() -> NSView {
        let b = NSBox()
        b.boxType = .separator
        return b
    }

    func refresh() {
        let color: NSColor
        switch server.state {
        case .stopped:
            statusLabel.stringValue = "Server stopped"; color = .systemGray
            startButton.title = "Start Server"; startButton.isEnabled = true
        case .starting:
            statusLabel.stringValue = "Starting…"; color = .systemOrange
            startButton.title = "Stop Server"; startButton.isEnabled = true
        case .running:
            statusLabel.stringValue = "Server running"; color = .systemGreen
            startButton.title = "Stop Server"; startButton.isEnabled = true
        }
        statusDot.layer?.backgroundColor = color.cgColor
        portField.isEnabled = server.state == .stopped
        httpsCheck.isEnabled = server.state == .stopped

        urlStack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        if server.studentURLs.isEmpty {
            urlStack.addArrangedSubview(label(server.state == .running ? "No network address found." : "Start the server to see addresses.",
                                              color: .secondaryLabelColor))
        }
        for u in server.studentURLs {
            let b = NSButton(title: u, target: self, action: #selector(copyURL(_:)))
            b.bezelStyle = .inline
            b.font = .monospacedSystemFont(ofSize: 15, weight: .medium)
            b.toolTip = "Click to copy"
            urlStack.addArrangedSubview(b)
        }
        if server.state == .running, !openedStartTab {
            openedStartTab = true
            // `open ClassJudge.app --args -startTab dashboard` opens straight into the dashboard
            if UserDefaults.standard.string(forKey: "startTab") == "dashboard" { tabs.selectTabViewItem(at: 1) }
        }
        if server.state == .running, tabs.selectedTabViewItem?.identifier as? String == "dashboard" {
            loadDashboard()
        }
        if server.state == .stopped { dashboardLoadedFor = nil }
    }

    func appendLog(_ s: String) {
        let attr = NSAttributedString(string: s, attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 11, weight: .regular), .foregroundColor: NSColor.labelColor])
        logView.textStorage?.append(attr)
        if let ts = logView.textStorage, ts.length > 400_000 {
            ts.deleteCharacters(in: NSRange(location: 0, length: ts.length - 300_000))
        }
        logView.scrollToEndOfDocument(nil)
    }

    func loadDashboard() {
        guard let url = server.dashboardURL else {
            webView.loadHTMLString("<body style='font:15px -apple-system;color:gray;display:grid;place-items:center;height:90vh'>"
                                   + "Start the server to open the dashboard.</body>", baseURL: nil)
            return
        }
        if dashboardLoadedFor != url {
            dashboardLoadedFor = url
            webView.load(URLRequest(url: url))
        }
    }

    @objc func toggleServer() {
        if server.state == .stopped {
            let p = Int(portField.stringValue.trimmingCharacters(in: .whitespaces)) ?? 0
            guard (1024...65535).contains(p) else {
                let a = NSAlert(); a.messageText = "Choose a port between 1024 and 65535."; a.runModal(); return
            }
            server.port = p
            server.https = httpsCheck.state == .on
            server.start()
        } else {
            server.stop()
        }
    }

    @objc func copyURL(_ sender: NSButton) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(sender.title, forType: .string)
        let old = sender.title
        sender.title = "Copied!"
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { sender.title = old }
    }

    @objc func openInBrowser() {
        if let u = server.dashboardURL { NSWorkspace.shared.open(u) }
    }

    @objc func openStudentPage() {
        guard let u = server.dashboardURL, var c = URLComponents(url: u, resolvingAgainstBaseURL: false) else { return }
        c.path = "/"
        if let url = c.url { NSWorkspace.shared.open(url) }
    }

    @objc func openDataFolder() {
        try? FileManager.default.createDirectory(at: server.dataDir, withIntermediateDirectories: true)
        NSWorkspace.shared.activateFileViewerSelecting([server.dataDir])
    }

    @objc func reloadDashboard() {
        dashboardLoadedFor = nil
        tabs.selectTabViewItem(at: 1)
        loadDashboard()
    }

    @objc func showServerTab() { tabs.selectTabViewItem(at: 0) }
    @objc func showDashboardTab() { tabs.selectTabViewItem(at: 1) }
}

extension MainWindowController: NSTabViewDelegate {
    func tabView(_ tabView: NSTabView, didSelect tabViewItem: NSTabViewItem?) {
        if tabViewItem?.identifier as? String == "dashboard" { loadDashboard() }
    }
}

// MARK: - App delegate & menus

final class AppDelegate: NSObject, NSApplicationDelegate {
    let server = ServerController()
    var main: MainWindowController!

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        main = MainWindowController(server: server)
        main.window?.center()
        main.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)

        if !ServerController.commandLineToolsInstalled() {
            let a = NSAlert()
            a.messageText = "ClassJudge needs Apple’s Command Line Tools"
            a.informativeText = "They provide Python 3 and the C++ compiler used to run and grade code. "
                + "Click Install, wait for the installer to finish, then start the server."
            a.addButton(withTitle: "Install")
            a.addButton(withTitle: "Later")
            if a.runModal() == .alertFirstButtonReturn {
                let p = Process()
                p.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
                p.arguments = ["--install"]
                try? p.run()
            }
            return
        }
        server.start()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { main.showWindow(nil) }
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        server.stop(wait: true)
        return .terminateNow
    }

    @objc func showMainWindow() { main.showWindow(nil) }
    @objc func openReadme() { NSWorkspace.shared.open(URL(string: "https://github.com/orangetheorange/CodeChef#readme")!) }

    private func buildMenu() {
        let menu = NSMenu()

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About \(appName)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide \(appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit \(appName) (stops the server)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        menu.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        menu.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        let s1 = view.addItem(withTitle: "Server", action: #selector(MainWindowController.showServerTab), keyEquivalent: "1")
        let s2 = view.addItem(withTitle: "Teacher Dashboard", action: #selector(MainWindowController.showDashboardTab), keyEquivalent: "2")
        let s3 = view.addItem(withTitle: "Reload Dashboard", action: #selector(MainWindowController.reloadDashboard), keyEquivalent: "r")
        [s1, s2, s3].forEach { $0.target = nil }
        viewItem.submenu = view
        menu.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        let show = win.addItem(withTitle: "ClassJudge Window", action: #selector(showMainWindow), keyEquivalent: "0")
        show.target = self
        winItem.submenu = win
        menu.addItem(winItem)
        NSApp.windowsMenu = win

        let helpItem = NSMenuItem()
        let help = NSMenu(title: "Help")
        let readme = help.addItem(withTitle: "ClassJudge Help", action: #selector(openReadme), keyEquivalent: "?")
        readme.target = self
        helpItem.submenu = help
        menu.addItem(helpItem)

        NSApp.mainMenu = menu
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
