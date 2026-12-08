// DesktopLive — renders a local HTML file (the MARVIN brain map) as true
// desktop wallpaper: a borderless window pinned to the desktop window
// level, behind icons, with no dock icon and no menu-bar item at all.
//
// This is not a hack against anything private — NSWindow.Level and
// CGWindowLevelForKey are public AppKit/CoreGraphics API, the same
// mechanism third-party "live wallpaper" apps use. We're just not
// shipping the menu-bar extra, settings UI, or App Store wrapper around
// it, since none of that is needed for one fixed local file.
//
// Build:  swiftc -O main.swift EventLog.swift Recovery.swift -o DesktopLive   (tests: ./test.sh)
// Run:    ./DesktopLive [path-to-html]   (defaults to ../index.html)

import Cocoa
import WebKit

let htmlPath: String = {
    if CommandLine.arguments.count > 1 {
        return CommandLine.arguments[1]
    }
    // #filePath is a compile-time constant and shouldn't depend on how the
    // binary is later launched — but it did resolve differently under
    // launchd vs. a manual shell run (root "/" instead of the real compile
    // path). Using NSHomeDirectory() directly instead of trusting it.
    return NSHomeDirectory() + "/.agents/brain-map/index.html"
}()

// Why the wallpaper did or didn't draw (#136) — see EventLog.swift.
let eventLog = EventLog(path: URL(fileURLWithPath: NSHomeDirectory() + "/.claude/logs/desktoplive.log"))

func describe(_ screen: NSScreen) -> [String] {
    let f = screen.frame
    return ["screen", screen.localizedName,
            "frame", "\(Int(f.origin.x)),\(Int(f.origin.y)),\(Int(f.width)),\(Int(f.height))",
            "scale", "\(screen.backingScaleFactor)"]
}

func screenInfo(_ screen: NSScreen) -> ScreenInfo {
    let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? 0
    return ScreenInfo(id: id, name: screen.localizedName, frame: screen.frame)
}

func screenSet() -> String {
    NSScreen.screens.map { s in
        let f = s.frame
        return "\(s.localizedName)@\(Int(f.width))x\(Int(f.height))"
    }.joined(separator: ";")
}

let plainFileURL = URL(fileURLWithPath: htmlPath)
let readAccessDir = plainFileURL.deletingLastPathComponent()

// ?wallpaper=1 tells the page to hide its interactive chrome (legend, mode
// tabs, tooltip, footer) — none of it is clickable once the window ignores
// mouse events below, so leaving it visible just reads as a stray window.
var wallpaperComponents = URLComponents(url: plainFileURL, resolvingAgainstBaseURL: false)!
wallpaperComponents.query = "wallpaper=1"
let fileURL = wallpaperComponents.url ?? plainFileURL

guard FileManager.default.fileExists(atPath: fileURL.path) else {
    eventLog.write("exit", "reason", "no page file", "path", fileURL.path)
    FileHandle.standardError.write("DesktopLive: no file at \(fileURL.path)\n".data(using: .utf8)!)
    exit(1)
}

final class DesktopWebView: WKWebView {
    var displayID: UInt32 = 0 // the screen this view's window belongs to — the liveness key

    // Wallpaper is looked at, not clicked — pass all mouse events through
    // to the desktop/icons underneath, exactly like a real wallpaper.
    override func hitTest(_ point: NSPoint) -> NSView? { nil }
}

let activityURL = readAccessDir.appendingPathComponent("activity.jsonl")
let demoEventsURL = readAccessDir.appendingPathComponent("demo-events.jsonl")
let treeDataURL = readAccessDir.appendingPathComponent("tree-data.json")
let workURL = readAccessDir.appendingPathComponent("work.json") // the Body and Work layout's workers (#854)
// Cross-Machine Network liveness — read directly rather than through a
// generate.py regeneration cycle, so a disconnect shows up within one poll
// interval instead of waiting for the next full graph rebuild (see ADR 0020).
let networkURL = URL(fileURLWithPath: NSHomeDirectory() + "/.claude/marvin-network.json")
let tailscaleBinary = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"

// How long a page may go without drawing a new frame before it's reloaded (#176).
let livenessLimit: TimeInterval = 20

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    // One wallpaper window per screen, keyed by display id (#175).
    var windows: [UInt32: NSWindow] = [:]
    var webViews: [DesktopWebView] { windows.values.compactMap { $0.contentView as? DesktopWebView } }
    let liveness = Liveness(limit: livenessLimit)
    var livenessCheckTimer: Timer?
    var reconcileWork: DispatchWorkItem?
    var lastScreenSet = ""
    var lastMTime: Date?
    var lastWorkMTime: Date?
    var reloadTimer: Timer?
    var activityTimer: Timer?
    var demoTimer: Timer?
    var livenessTimer: Timer?
    var renderTimer: Timer?
    var lastActivityLine: String? // by content: the file is trimmed to 500 lines, so its count stops growing
    var lastDemoLineCount = 0
    var lastDeviceOnline: [String: Bool] = [:]
    // Last renderFrame outcome per window ("ok", "missing", "error: ..."),
    // so only changes get logged, not 24 lines a second.
    var drawState: [UInt32: String] = [:]
    // Track whether each window is attempting to load from the map server (#176).
    var attemptingMapServer: [UInt32: Bool] = [:]
    var sigtermSource: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory) // no Dock icon, no menu bar
        eventLog.write("launch", "pid", "\(ProcessInfo.processInfo.processIdentifier)",
                       "page", fileURL.absoluteString, "screens", screenSet())
        observeSystemEvents()

        lastScreenSet = screenSet()
        applyReconcile()

        lastMTime = mtime()
        lastActivityLine = currentLines(activityURL).last
        lastDemoLineCount = currentLines(demoEventsURL).count
        // Cheap poll (a single stat() call), not continuous work — a real
        // update pushes fresh tree/synapses data in place (see
        // checkForUpdate) instead of reloading the page, so a real skill
        // being added/removed animates the same way the demo does instead
        // of the whole graph flashing back into existence.
        reloadTimer = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            self?.checkForUpdate()
        }
        // Faster polls for activity/demo — small files, pushed into the
        // page directly via evaluateJavaScript rather than relying on the
        // page's own fetch() (unreliable for file:// origins across
        // WebKit versions — see template.html's comment on this).
        activityTimer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            self?.checkForActivity()
            self?.checkForWork()
        }
        demoTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            self?.checkForDemoEvents()
        }
        // Slower poll than activity/demo — shells out to a real process
        // (tailscale status) rather than reading a small local file, so it's
        // not free the way the others are. 18s keeps a disconnect visible
        // within one poll interval without running it constantly.
        livenessTimer = Timer.scheduledTimer(withTimeInterval: 18, repeats: true) { [weak self] _ in
            self?.checkDeviceLiveness()
        }
        checkDeviceLiveness() // don't wait 18s for the first status on launch

        // Drives the page's whole animation/rotation loop from the Swift
        // side instead of letting it self-schedule via requestAnimationFrame.
        // These windows sit at desktopLevel+1 — permanently behind every
        // normal window by design — which WebKit's own occluded-view power
        // saving treats as "not visible" and suspends rAF for, silently
        // freezing the graph (confirmed 2026-07-17: the render code itself
        // is correct, draw() just never got called). A plain Swift Timer
        // isn't subject to that throttling, same reasoning as activityTimer/
        // demoTimer/livenessTimer above. template.html skips its own rAF
        // self-scheduling in wallpaper mode specifically so this is the only
        // driver — never run both: even though yaw/fitScale are now
        // time-based (real elapsed seconds, not a fixed per-call delta —
        // see template.html's draw()), a second concurrent driver would
        // still double-invoke draw() per real frame for no benefit.
        // 24fps rather than 30: this is slow ambient rotation, not
        // something needing high frame rate, and cutting 6 evaluateJavaScript
        // round-trips/sec measurably reduces load — tuned alongside the DPR
        // cap above for the lag reported on both machines 2026-07-17.
        renderTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 24.0, repeats: true) { [weak self] _ in
            self?.renderFrame()
        }
        livenessCheckTimer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            self?.checkLiveness()
        }
    }

    // ── windows (#175): one per screen, matching its frame ──────────────

    func makeWindow(for screen: NSScreen, id: UInt32) -> NSWindow {
        let window = NSWindow(
            contentRect: screen.frame,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false,
            screen: screen
        )
        // One level above the desktop picture itself, but still below
        // the desktop icons layer — the same slot real wallpaper apps use.
        let desktopLevel = Int(CGWindowLevelForKey(.desktopWindow))
        window.level = NSWindow.Level(rawValue: desktopLevel + 1)
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle, .fullScreenAuxiliary]
        window.isOpaque = true
        window.backgroundColor = NSColor.black
        window.ignoresMouseEvents = true
        window.hasShadow = false
        window.isReleasedWhenClosed = false

        let webView = DesktopWebView(frame: NSRect(origin: .zero, size: screen.frame.size))
        webView.displayID = id
        webView.autoresizingMask = [.width, .height]
        webView.setValue(false, forKey: "drawsBackground") // avoid a white flash before first paint
        webView.navigationDelegate = self
        eventLog.write("window-created", pairs: describe(screen))
        load(webView)

        window.contentView = webView
        window.orderBack(nil)
        return window
    }

    func load(_ webView: DesktopWebView) {
        liveness.start("\(webView.displayID)", at: Date())
        attemptingMapServer[webView.displayID] = true
        webView.load(URLRequest(url: mapServerURL(port: mapServerPort)))
    }

    // Display changes arrive in bursts (60 identical notifications a second
    // after a wake, seen in the #174 log), so act once things go quiet.
    func scheduleReconcile(_ reason: String) {
        reconcileWork?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.applyReconcile(reason: reason) }
        reconcileWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.0, execute: work)
    }

    func applyReconcile(reason: String? = nil) {
        let screens = NSScreen.screens
        let plan = reconcile(screens: screens.map(screenInfo), windows: windows.mapValues { $0.frame })
        guard !plan.isEmpty else { return }
        let before = windowSet()
        for info in plan.create {
            guard let screen = screens.first(where: { screenInfo($0).id == info.id }) else { continue }
            windows[info.id] = makeWindow(for: screen, id: info.id)
        }
        for info in plan.resize {
            windows[info.id]?.setFrame(info.frame, display: true)
            eventLog.write("window-resized", "screen", info.name,
                           "frame", "\(Int(info.frame.origin.x)),\(Int(info.frame.origin.y)),\(Int(info.frame.width)),\(Int(info.frame.height))")
        }
        for id in plan.remove {
            windows[id]?.orderOut(nil)
            windows[id]?.close()
            windows[id] = nil
            liveness.forget("\(id)")
            drawState[id] = nil
            eventLog.write("window-removed", "display", "\(id)")
        }
        if let reason = reason {
            eventLog.write("windows-rebuilt", "reason", reason, "before", before, "after", windowSet(), "screens", screenSet())
        }
    }

    // ── liveness (#176): reload a page that stops drawing ─────────────────

    func checkLiveness() {
        for (key, seconds) in liveness.stalled(at: Date()) {
            guard let webView = webViews.first(where: { "\($0.displayID)" == key }) else { liveness.forget(key); continue }
            eventLog.write("page-reload", "reason", "not drawing", "seconds", "\(Int(seconds))",
                           "screen", webView.window?.screen?.localizedName ?? "none")
            load(webView)
        }
    }

    func renderFrame() {
        for webView in webViews {
            let id = webView.displayID
            let screen = webView.window?.screen?.localizedName ?? "none"
            // Returns the page's count of frames really drawn (-1: no page to draw with).
            webView.evaluateJavaScript(
                "window.renderFrame ? (window.renderFrame(performance.now()), window.framesDrawn) : -1") { [weak self] result, error in
                guard let self = self else { return }
                let (frames, state) = parseFrameResult(result, error: error)
                if frames >= 0 { self.liveness.report("\(id)", frames: frames, at: Date()) }
                guard self.drawState[id] != state else { return }
                self.drawState[id] = state
                // "missing" = page not loaded (or crashed) so there's nothing to draw with.
                eventLog.write("draw", "state", state, "screen", screen)
            }
        }
    }

    // Logged (#174), and acted on: screen and session changes rebuild the
    // windows (#175); while the screens sleep, pages aren't expected to draw (#176).
    func observeSystemEvents() {
        let ws = NSWorkspace.shared.notificationCenter
        let events: [(Notification.Name, String)] = [
            (NSWorkspace.willSleepNotification, "sleep"),
            (NSWorkspace.didWakeNotification, "wake"),
            (NSWorkspace.screensDidSleepNotification, "screens-sleep"),
            (NSWorkspace.screensDidWakeNotification, "screens-wake"),
            (NSWorkspace.sessionDidResignActiveNotification, "session-inactive"),
            (NSWorkspace.sessionDidBecomeActiveNotification, "session-active"),
        ]
        for (name, label) in events {
            ws.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                guard let self = self else { return }
                eventLog.write(label, "screens", screenSet(), "windows", self.windowSet())
                switch label {
                case "sleep", "screens-sleep", "session-inactive":
                    self.liveness.pause()
                case "wake", "screens-wake", "session-active":
                    self.liveness.resume(at: Date())
                    self.scheduleReconcile(label)
                default: break
                }
                // Peer care (#898): only real system sleep and wake are told to the watchers. Screens sleeping or the
                // session going inactive leave the Mac running, and calling that "sleeping" would excuse a hang.
                if label == "sleep" { self.announcePeerState("sleeping") }
                if label == "wake" { self.announcePeerState("awake") }
            }
        }
        // No "shutting-down" from here: willPowerOffNotification also fires on logout, which leaves the Mac up.
        // Planned restarts say it from nightly_reset.restart instead.
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            guard let self = self else { return }
            // Only a real change is logged; the bursts of identical ones aren't.
            let screens = screenSet()
            if screens != self.lastScreenSet {
                eventLog.write("display-change", "screens", screens, "windows", self.windowSet())
                self.lastScreenSet = screens
            }
            self.scheduleReconcile("display-change")
        }
        // launchd stops jobs (and the daily restart pkills it) with SIGTERM,
        // which skips applicationWillTerminate — catch it so exits are visible.
        signal(SIGTERM, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        source.setEventHandler {
            eventLog.write("exit", "reason", "SIGTERM")
            exit(0)
        }
        source.resume()
        sigtermSource = source
    }

    // Each window's current frame, to compare with screenSet() after a change.
    func windowSet() -> String {
        windows.values.map { w in
            let f = w.frame
            return "\(w.screen?.localizedName ?? "offscreen")@\(Int(f.width))x\(Int(f.height))"
        }.joined(separator: ";")
    }

    // Tell this machine's watchers a word (sleeping, awake) through `peer_care.py announce`: best-effort, off the main
    // thread, one at a time, and a repeat of the word just sent is skipped. Not delayed: after willSleep the Mac has
    // only seconds before it sleeps.
    let announceQueue = DispatchQueue(label: "desktoplive.peer-care")
    var lastAnnounced: String?

    func announcePeerState(_ word: String) {
        if lastAnnounced == word { return }
        lastAnnounced = word
        let home = NSHomeDirectory()
        let python = "\(home)/.agents/venv/bin/python"
        let lib = "\(home)/.agents/lib/peer_care.py"
        announceQueue.async {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = [lib, "announce", word]
            do {
                try process.run()
                process.waitUntilExit()
                if process.terminationStatus != 0 {
                    let code = process.terminationStatus
                    DispatchQueue.main.async { eventLog.write("peer-care-announce", "word", word, "exit", "\(code)") }
                }
            } catch {
                let why = "\(error)"
                DispatchQueue.main.async { eventLog.write("peer-care-announce", "word", word, "error", why) }
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        eventLog.write("exit", "reason", "terminate")
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let webView = webView as? DesktopWebView else { return }
        eventLog.write("page-loaded", "screen", webView.window?.screen?.localizedName ?? "none")
        attemptingMapServer[webView.displayID] = false
        lastWorkMTime = nil
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        guard let webView = webView as? DesktopWebView else { return }
        let id = webView.displayID
        let screen = webView.window?.screen?.localizedName ?? "none"

        // Ignore cancelled navigations (-999) and frame load interrupted (102):
        // these occur when a new load cancels an earlier in-flight one, not actual server down.
        let nsError = error as NSError
        if nsError.code == NSURLErrorCancelled || nsError.code == 102 { return }

        if attemptingMapServer[id] == true {
            eventLog.write("map-server-down", "screen", screen, "error", error.localizedDescription)
            attemptingMapServer[id] = false
            webView.loadHTMLString(mapServerDownHTML(), baseURL: nil)
        } else {
            eventLog.write("page-load-failed", "screen", screen, "error", error.localizedDescription)
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard let webView = webView as? DesktopWebView else { return }
        let id = webView.displayID
        let screen = webView.window?.screen?.localizedName ?? "none"

        // Ignore cancelled navigations (-999) and frame load interrupted (102).
        let nsError = error as NSError
        if nsError.code == NSURLErrorCancelled || nsError.code == 102 { return }

        if attemptingMapServer[id] == true {
            eventLog.write("map-server-down", "screen", screen, "error", error.localizedDescription)
            attemptingMapServer[id] = false
            webView.loadHTMLString(mapServerDownHTML(), baseURL: nil)
        } else {
            eventLog.write("page-load-failed", "screen", screen, "error", error.localizedDescription)
        }
    }

    // WebKit's content process died: the window would go black and stay that
    // way, so load the page again (#176).
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        let screen = webView.window?.screen?.localizedName ?? "none"
        eventLog.write("page-process-died", "screen", screen)
        guard let webView = webView as? DesktopWebView else { return }
        eventLog.write("page-reload", "reason", "page process died", "screen", screen)
        load(webView)
    }

    func mtime() -> Date? {
        (try? FileManager.default.attributesOfItem(atPath: treeDataURL.path))?[.modificationDate] as? Date
    }

    func checkForUpdate() {
        guard let m = mtime(), m != lastMTime else { return }
        lastMTime = m
        // treeCall (Activity.swift) also passes tree-data.json's "work", the Body and Work layout (#854).
        guard let text = try? String(contentsOf: treeDataURL, encoding: .utf8), let js = treeCall(text: text) else {
            // tree-data.json didn't parse (e.g. generate.py mid-write) — fall
            // back to a full reload rather than silently staying stale.
            eventLog.write("page-reload", "reason", "tree-data.json did not parse")
            for webView in webViews { load(webView) }
            return
        }
        for webView in webViews { webView.evaluateJavaScript(js, completionHandler: nil) }
    }

    // work.json is rewritten whole when a helper or builder starts or stops (lib/work_nudge.py): push it on change,
    // and again after a page load (didFinish clears lastWorkMTime), so a fresh page gets the current workers.
    func checkForWork() {
        let m = (try? FileManager.default.attributesOfItem(atPath: workURL.path))?[.modificationDate] as? Date
        guard let m = m, m != lastWorkMTime else { return }
        lastWorkMTime = m
        guard let text = try? String(contentsOf: workURL, encoding: .utf8), let js = workCall(text: text) else { return }
        for webView in webViews { webView.evaluateJavaScript(js, completionHandler: nil) }
    }

    func currentLines(_ url: URL) -> [String] {
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return [] }
        return text.split(separator: "\n").map(String.init)
    }

    func checkForActivity() {
        let lines = currentLines(activityURL)
        let newLines = newActivityLines(lines, after: lastActivityLine)
        if let tail = lines.last { lastActivityLine = tail }
        // The whole line goes to the page (Activity.swift): it pairs a skill call with the next event in the same
        // session to light a thread (#843), which a bare skill id can't do.
        for line in newLines {
            guard let js = activityCall(line: String(line)) else { continue }
            for webView in webViews { webView.evaluateJavaScript(js, completionHandler: nil) }
        }
    }

    // demo.py writes {"type":"add","node":{...},"parent":"..."} or
    // {"type":"remove","id":"..."} — a lighter channel than a full
    // tree-data.json regeneration, purely for showing the animation live
    // without touching any real skill file.
    func checkForDemoEvents() {
        let lines = currentLines(demoEventsURL)
        guard lines.count > lastDemoLineCount else {
            if lines.count < lastDemoLineCount { lastDemoLineCount = lines.count }
            return
        }
        let newLines = lines[lastDemoLineCount...]
        lastDemoLineCount = lines.count
        for line in newLines {
            guard let data = line.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let type = obj["type"] as? String else { continue }
            var js = ""
            if type == "add", let node = obj["node"], let parent = obj["parent"] as? String,
               let nodeJSON = try? JSONSerialization.data(withJSONObject: node),
               let nodeStr = String(data: nodeJSON, encoding: .utf8) {
                let escapedParent = parent.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'")
                js = "if (window.demoAddNode) window.demoAddNode(\(nodeStr), '\(escapedParent)');"
            } else if type == "remove", let id = obj["id"] as? String {
                let escaped = id.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'")
                js = "if (window.demoRemoveNode) window.demoRemoveNode('\(escaped)');"
            }
            guard !js.isEmpty else { continue }
            for webView in webViews { webView.evaluateJavaScript(js, completionHandler: nil) }
        }
    }

    // marvin-network.json's "devices" dict maps a device id (e.g.
    // "macbook-pro-1") to registration info including tailscale_hostname —
    // read fresh each poll (cheap, small file) so a newly-registered device
    // picks up liveness with no restart.
    func loadDevices() -> [String: String] {
        guard let data = try? Data(contentsOf: networkURL),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let devices = obj["devices"] as? [String: Any] else { return [:] }
        var out: [String: String] = [:]
        for (id, info) in devices {
            if let info = info as? [String: Any], let host = info["tailscale_hostname"] as? String {
                out[host] = id
            }
        }
        return out
    }

    func runTailscaleStatus() -> [String: Any]? {
        guard FileManager.default.fileExists(atPath: tailscaleBinary) else { return nil }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tailscaleBinary)
        process.arguments = ["status", "--json"]
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        guard (try? process.run()) != nil else { return nil }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }

    // tailscale's DNSName is "<hostname>.<tailnet-id>.ts.net." —
    // marvin-network.json only stores the bare hostname prefix (we don't
    // otherwise track the tailnet id), so match on that instead of the
    // full DNS name.
    func hostnamePrefix(_ dnsName: String) -> String {
        String(dnsName.split(separator: ".").first ?? "")
    }

    func checkDeviceLiveness() {
        let devices = loadDevices()
        guard !devices.isEmpty, let status = runTailscaleStatus() else { return }

        var seen: [String: Bool] = [:]
        if let selfInfo = status["Self"] as? [String: Any], let dns = selfInfo["DNSName"] as? String {
            // This machine is rendering the graph right now, so it's online
            // by definition even if the field is ever missing/false.
            seen[hostnamePrefix(dns)] = (selfInfo["Online"] as? Bool) ?? true
        }
        if let peers = status["Peer"] as? [String: Any] {
            for (_, v) in peers {
                guard let peer = v as? [String: Any], let dns = peer["DNSName"] as? String else { continue }
                seen[hostnamePrefix(dns)] = (peer["Online"] as? Bool) ?? false
            }
        }

        for (host, deviceId) in devices {
            let online = seen[host] ?? false
            if lastDeviceOnline[deviceId] == online { continue } // unchanged — skip the JS call
            lastDeviceOnline[deviceId] = online
            let escaped = deviceId.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'")
            let js = "if (window.setDeviceStatus) window.setDeviceStatus('\(escaped)', \(online));"
            for webView in webViews { webView.evaluateJavaScript(js, completionHandler: nil) }
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
