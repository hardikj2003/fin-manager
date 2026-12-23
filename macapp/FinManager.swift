// Fin Manager.app: a native window around the local dashboard.
// Starts the Python engine (python -m finmgr serve) as a child process, shows the dashboard in a
// WKWebView, and can keep running from the menu bar so the inbox is still watched when closed.

import Cocoa
import WebKit

let serverURL = URL(string: "http://127.0.0.1:8765/")!
let healthURL = URL(string: "http://127.0.0.1:8765/api/settings")!
let launchAgentLabel = "com.finmanager.app"

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    var window: NSWindow?
    var webView: WKWebView!
    var server: Process?
    var statusItem: NSStatusItem?
    var quitting = false
    var loginItem: NSMenuItem!
    var backgroundItem: NSMenuItem!

    let defaults = UserDefaults.standard
    var projectPath: String { Bundle.main.object(forInfoDictionaryKey: "FMProjectPath") as! String }
    var keepRunning: Bool {
        get { defaults.bool(forKey: "keepRunningInBackground") }
        set { defaults.set(newValue, forKey: "keepRunningInBackground") }
    }
    var launchAgentPath: String {
        NSHomeDirectory() + "/Library/LaunchAgents/\(launchAgentLabel).plist"
    }
    var logPath: String { NSHomeDirectory() + "/Library/Logs/Fin Manager.log" }

    // MARK: lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        // The dashboard is rebuilt in place; drop cached pages so a new version always shows.
        // (Local storage such as the remembered account is kept.)
        WKWebsiteDataStore.default().removeData(
            ofTypes: [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache],
            modifiedSince: .distantPast) {}
        buildMenu()
        ensureServer()
        if CommandLine.arguments.contains("--background") {
            enterBackground()
        } else {
            showWindow()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showWindow() }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return !keepRunning
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        if let s = server, s.isRunning {
            s.terminate()
            s.waitUntilExit()
        }
    }

    // MARK: server

    func isServerUp(_ done: @escaping (Bool) -> Void) {
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 1
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            let ok = (resp as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { done(ok) }
        }.resume()
    }

    func ensureServer() {
        isServerUp { up in
            if !up { self.startServer() }
        }
    }

    func startServer() {
        let python = projectPath + "/.venv/bin/python"
        guard FileManager.default.isExecutableFile(atPath: python) else {
            showError("Python environment not found at \(python).\n\nRun macapp/build.sh again to set it up.")
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.arguments = ["-m", "finmgr", "serve"]
        p.currentDirectoryURL = URL(fileURLWithPath: projectPath)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        FileManager.default.createFile(atPath: logPath, contents: nil)
        if let log = FileHandle(forWritingAtPath: logPath) {
            log.seekToEndOfFile()
            p.standardOutput = log
            p.standardError = log
        }
        p.terminationHandler = { proc in
            DispatchQueue.main.async {
                if !self.quitting && proc.terminationStatus != 0 {
                    self.showError("The Fin Manager engine stopped (exit \(proc.terminationStatus)).\n\nDetails: \(self.logPath)")
                }
            }
        }
        do {
            try p.run()
            server = p
        } catch {
            showError("Could not start the engine: \(error.localizedDescription)")
        }
    }

    /// Poll until the engine answers, then load the dashboard.
    func loadWhenReady(attempt: Int = 0) {
        isServerUp { up in
            if up {
                self.webView.load(URLRequest(url: serverURL, cachePolicy: .reloadIgnoringLocalCacheData))
            } else if attempt < 120 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.loadWhenReady(attempt: attempt + 1) }
            } else {
                self.showError("The engine didn't start within 30 seconds.\n\nDetails: \(self.logPath)")
            }
        }
    }

    // MARK: window

    func showWindow() {
        NSApp.setActivationPolicy(.regular)
        if window == nil {
            let config = WKWebViewConfiguration()
            config.websiteDataStore = .default()
            webView = WKWebView(frame: .zero, configuration: config)
            webView.uiDelegate = self
            webView.navigationDelegate = self
            webView.setValue(false, forKey: "drawsBackground")

            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                             backing: .buffered, defer: false)
            w.title = "Fin Manager"
            w.minSize = NSSize(width: 720, height: 520)
            w.contentView = webView
            w.delegate = self
            w.isReleasedWhenClosed = false
            w.setFrameAutosaveName("MainWindow")
            if !w.setFrameUsingName("MainWindow") { w.center() }
            window = w
            webView.loadHTMLString(Self.splashHTML("Starting Fin Manager…"), baseURL: nil)
            loadWhenReady()
        }
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        removeStatusItem()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if keepRunning {
            sender.orderOut(nil)
            enterBackground()
            return false
        }
        return true
    }

    func enterBackground() {
        NSApp.setActivationPolicy(.accessory)
        showStatusItem()
    }

    func showError(_ message: String) {
        if window == nil { showWindow() }
        webView?.loadHTMLString(Self.splashHTML(message), baseURL: nil)
    }

    static func splashHTML(_ text: String) -> String {
        let safe = text.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: "\n", with: "<br>")
        return """
        <html><body style="margin:0;height:100vh;display:grid;place-items:center;font:15px -apple-system;
        background:#f9f9f7;color:#52514e"><style>@media (prefers-color-scheme: dark){body{background:#0d0d0d!important;
        color:#c3c2b7!important}}</style><div style="text-align:center;max-width:520px;padding:24px">\(safe)</div></body></html>
        """
    }

    // MARK: menu bar item (background mode)

    func showStatusItem() {
        guard statusItem == nil else { return }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "indianrupeesign.circle", accessibilityDescription: "Fin Manager")
        let menu = NSMenu()
        menu.addItem(withTitle: "Open Fin Manager", action: #selector(openFromStatus), keyEquivalent: "")
        menu.addItem(withTitle: "Open Inbox Folder", action: #selector(openInbox), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Fin Manager", action: #selector(quit), keyEquivalent: "")
        item.menu = menu
        statusItem = item
    }

    func removeStatusItem() {
        if let s = statusItem { NSStatusBar.system.removeStatusItem(s) }
        statusItem = nil
    }

    @objc func openFromStatus() { showWindow() }
    @objc func quit() { NSApp.terminate(nil) }
    @objc func reload() { webView?.reloadFromOrigin() }

    @objc func openInbox() {
        let inbox = URL(fileURLWithPath: projectPath + "/data/inbox")
        try? FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true)
        NSWorkspace.shared.open(inbox)
    }

    // MARK: settings toggles

    @objc func toggleKeepRunning() {
        keepRunning.toggle()
        backgroundItem.state = keepRunning ? .on : .off
    }

    @objc func toggleLogin() {
        let fm = FileManager.default
        if fm.fileExists(atPath: launchAgentPath) {
            try? fm.removeItem(atPath: launchAgentPath)
        } else {
            let plist: [String: Any] = [
                "Label": launchAgentLabel,
                "ProgramArguments": ["/usr/bin/open", "-g", "-a", Bundle.main.bundlePath, "--args", "--background"],
                "RunAtLoad": true,
            ]
            try? fm.createDirectory(atPath: (launchAgentPath as NSString).deletingLastPathComponent,
                                    withIntermediateDirectories: true)
            if let data = try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0) {
                fm.createFile(atPath: launchAgentPath, contents: data)
            }
            // Starting at login only helps if the app stays alive to watch the inbox.
            keepRunning = true
            backgroundItem.state = .on
        }
        loginItem.state = fm.fileExists(atPath: launchAgentPath) ? .on : .off
    }

    // MARK: menus

    func buildMenu() {
        let main = NSMenu()

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Fin Manager", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        loginItem = appMenu.addItem(withTitle: "Open at Login", action: #selector(toggleLogin), keyEquivalent: "")
        loginItem.state = FileManager.default.fileExists(atPath: launchAgentPath) ? .on : .off
        backgroundItem = appMenu.addItem(withTitle: "Keep Running in Background", action: #selector(toggleKeepRunning), keyEquivalent: "")
        backgroundItem.state = keepRunning ? .on : .off
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Fin Manager", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Fin Manager", action: #selector(quit), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let fileItem = NSMenuItem()
        let fileMenu = NSMenu(title: "File")
        fileMenu.addItem(withTitle: "Open Inbox Folder", action: #selector(openInbox), keyEquivalent: "o")
        fileMenu.addItem(.separator())
        fileMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileItem.submenu = fileMenu
        main.addItem(fileItem)

        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        let redo = editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let viewMenu = NSMenu(title: "View")
        viewMenu.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = viewMenu
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let winMenu = NSMenu(title: "Window")
        winMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winMenu.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        winItem.submenu = winMenu
        main.addItem(winItem)
        NSApp.windowsMenu = winMenu

        NSApp.mainMenu = main
    }

    // MARK: WebKit delegates

    // <input type="file"> on the Import page
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window!) { resp in
            completionHandler(resp == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.beginSheetModal(for: window!) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window!) { resp in completionHandler(resp == .alertFirstButtonReturn) }
    }

    // Links that leave the local dashboard open in the default browser.
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url, let host = url.host,
           host != "127.0.0.1" && host != "localhost" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
