// 桌面应用的 macOS 外壳：一个小窗口 + 一个菜单栏图标（docs/desktop.md）。
// 界面是各平台共用的 desktop/app.html（消息约定写在它开头），这里只管系统的事：
// - 权限：看开没开、去开启。屏幕录制的结果在同一个进程里会一直是旧的，所以每次另起一个自己（--check）去查。
// - 后台：工作室作为子进程启动，权限算在本程序头上；端口上已经有一个（从终端启动的）就接上它，退出时也不停它。
//   自己启动的停了就再拉起来。带 --quiet 打开：不弹窗口、不打开网页（restart-studio.sh 重启时用）。
// - 菜单栏小卡片、系统通知、开机启动。
import Cocoa
import IOKit.hid
import ScreenCaptureKit
import ServiceManagement
import UserNotifications
import WebKit

let PORT = Int(ProcessInfo.processInfo.environment["CW_PORT"] ?? "") ?? 9999  // 换端口只用来测试
let BASE = "http://127.0.0.1:\(PORT)"
let INFO = Bundle.main.infoDictionary ?? [:]
// 安装包：Python、依赖和代码都在应用里（Resources/runtime），数据放在用户自己的「应用程序支持」文件夹；从源码装的用项目文件夹
let RUNTIME = Bundle.main.resourceURL?.appendingPathComponent("runtime/bin/python3.11")
let PACKAGED = INFO["CWPackaged"] as? Bool ?? false
let PROJECT = PACKAGED
  ? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("CyberWorker")
  : URL(fileURLWithPath: INFO["CWProject"] as? String ?? NSHomeDirectory())
let UV = INFO["CWUv"] as? String ?? NSHomeDirectory() + "/.local/bin/uv"
let LOGS = PROJECT.appendingPathComponent("user_data/logs")
let BAR_HEIGHT: CGFloat = 52       // app.css .bar
let UP_WAIT = 180.0                // 秒：启动后这么久还连不上算没起来（第一次要装依赖）
let QUIT_WAIT = 25.0               // 秒：让它自己收尾最多等多久，再不退就强制结束
let SEND_WAIT = 120.0              // 秒：退出前等正在发的推送发完，最多这么久
let CRASH = 15.0                   // 秒：起来没这么久就停了算没起来
let TELL_WAIT = 3.0                // 秒：重置完了，等网页来问最多这么久
let defaults = UserDefaults.standard

// ---------- 权限 ----------
// 系统没有接口问「完全磁盘访问权限」开没开：去读一个只有开了才读得到的系统文件。试过一次，应用就会出现在系统的列表里
func canReadAllFiles() -> Bool {
  let fd = open("/Library/Preferences/com.apple.TimeMachine.plist", O_RDONLY)
  if fd >= 0 { close(fd) }
  return fd >= 0
}
func permissionsNow() -> [String: Bool] {
  ["ax": AXIsProcessTrusted(), "screen": CGPreflightScreenCaptureAccess(),
   "input": IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) == kIOHIDAccessTypeGranted, "files": canReadAllFiles()]
}
if CommandLine.arguments.contains("--check") {
  let got = permissionsNow()
  print(["ax", "screen", "input", "files"].map { got[$0]! ? "1" : "0" }.joined())
  exit(0)
}

func portOpen() -> Bool {
  let fd = socket(AF_INET, SOCK_STREAM, 0)
  guard fd >= 0 else { return false }
  defer { close(fd) }
  var addr = sockaddr_in()
  addr.sin_family = sa_family_t(AF_INET)
  addr.sin_port = in_port_t(UInt16(PORT).bigEndian)
  addr.sin_addr.s_addr = inet_addr("127.0.0.1")
  return withUnsafePointer(to: &addr) {
    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 }
  }
}

// 恢复出厂设置清完了：后台已经停了，由这边在同一个端口上回网页一声（static/reset.js 在问）。没人问就等几秒算了
func tellPage() {
  let fd = socket(AF_INET, SOCK_STREAM, 0)
  guard fd >= 0 else { return }
  defer { close(fd) }
  var on: Int32 = 1, wait = timeval(tv_sec: 1, tv_usec: 0), addr = sockaddr_in()
  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &on, socklen_t(MemoryLayout<Int32>.size))
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &wait, socklen_t(MemoryLayout<timeval>.size))
  addr.sin_family = sa_family_t(AF_INET)
  addr.sin_port = in_port_t(UInt16(PORT).bigEndian)
  addr.sin_addr.s_addr = inet_addr("127.0.0.1")
  let bound = withUnsafePointer(to: &addr) {
    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 }
  }
  guard bound, listen(fd, 16) == 0 else { return }
  let began = Date()
  while Date().timeIntervalSince(began) < TELL_WAIT {
    let c = accept(fd, nil, nil)
    if c < 0 { continue }
    setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &wait, socklen_t(MemoryLayout<timeval>.size))
    setsockopt(c, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
    var buf = [UInt8](repeating: 0, count: 2048)
    let n = recv(c, &buf, buf.count, 0)
    let asks = n > 0 && String(decoding: buf[0..<n], as: UTF8.self).hasPrefix("GET /api/desktop/reset ")
    let body = asks ? "{\"state\":\"done\"}" : ""
    let out = "HTTP/1.1 \(asks ? "200 OK" : "503 Service Unavailable")\r\nContent-Type: application/json\r\nContent-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n\(body)"
    _ = out.withCString { send(c, $0, strlen($0), 0) }
    close(c)
    if asks { return }
  }
}

// ---------- 后台（工作室） ----------
final class Backend {
  enum Phase: String { case off, starting, up, failed, gone, closing }
  private(set) var phase = Phase.off { didSet { if phase != oldValue { changed() } } }
  private(set) var error = ""
  private(set) var mine = false            // 是本程序启动的（退出时要停）
  private var child: Process?
  private var orphan: pid_t = 0            // 上次本程序没正常退出，留下的那个
  private var since = Date()
  private var crashes = 0
  let changed: () -> Void
  private let pidFile = LOGS.appendingPathComponent("desktop-studio.pid")

  init(changed: @escaping () -> Void) { self.changed = changed }

  func start() {
    guard phase == .off || phase == .failed || phase == .gone else { return }
    if portOpen() {
      orphan = leftover()
      mine = orphan != 0
      since = Date()
      phase = .starting  // 能不能用看接口回不回话
      return
    }
    launch()
  }

  private func leftover() -> pid_t {
    guard let text = try? String(contentsOf: pidFile, encoding: .utf8), let pid = pid_t(text.trimmingCharacters(in: .whitespacesAndNewlines)),
          kill(pid, 0) == 0 else { return 0 }
    let ps = Process(), out = Pipe()  // 编号可能已经给了别的程序：认一下命令
    ps.executableURL = URL(fileURLWithPath: "/bin/ps")
    ps.arguments = ["-o", "command=", "-p", String(pid)]
    ps.standardOutput = out
    guard (try? ps.run()) != nil else { return 0 }
    let cmd = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
    return (cmd.contains("cyber-worker") || cmd.contains("cyber_worker")) && cmd.contains("studio") ? pid : 0
  }

  private func launch() {
    error = ""
    orphan = 0
    since = Date()
    try? FileManager.default.createDirectory(at: LOGS, withIntermediateDirectories: true)
    let log = LOGS.appendingPathComponent("studio.log")
    FileManager.default.createFile(atPath: log.path, contents: nil)
    let p = Process()
    if PACKAGED, let python = RUNTIME {
      p.executableURL = python
      p.arguments = ["-m", "cyber_worker.cli", "studio", "--port", String(PORT)]
    } else {
      p.executableURL = URL(fileURLWithPath: "/bin/sh")
      // 先把依赖对齐（没网就用现有的），再换成工作室本身：信号直接到它，不经过中间程序
      p.arguments = ["-c", "\"$CW_UV\" sync --inexact --quiet; exec .venv/bin/cyber-worker studio --port \(PORT)"]
    }
    p.currentDirectoryURL = PROJECT
    var env = ProcessInfo.processInfo.environment
    let home = NSHomeDirectory()
    env["PATH"] = "\(home)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    env["LANG"] = env["LANG"] ?? "zh_CN.UTF-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["CW_NO_BROWSER"] = "1"  // 打不打开网页由这边定
    env["CW_UV"] = UV
    if PACKAGED {
      env["CW_HELPERS"] = Bundle.main.resourceURL?.appendingPathComponent("helpers").path  // 编好的辅助程序
      env["CW_BUNDLED"] = Bundle.main.resourceURL?.appendingPathComponent("bundled").path  // 表情包和挑图的模型
      env["PYTHONDONTWRITEBYTECODE"] = "1"  // 应用里多出文件，签名就对不上了
      env["PYTHONNOUSERSITE"] = "1"
      env["PYTHONHOME"] = nil
      env["PYTHONPATH"] = nil
    }
    p.environment = env
    p.standardInput = FileHandle.nullDevice
    if let h = try? FileHandle(forWritingTo: log) { p.standardOutput = h; p.standardError = h }
    p.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.exited(p) } }
    do { try p.run() } catch {
      self.error = "启动不了：\(error.localizedDescription)"
      phase = .failed
      return
    }
    child = p
    mine = true
    try? String(p.processIdentifier).write(to: pidFile, atomically: true, encoding: .utf8)
    phase = .starting
  }

  private func exited(_ p: Process) {
    guard child === p else { return }
    child = nil
    mine = false
    try? FileManager.default.removeItem(at: pidFile)
    if phase == .closing { return }
    crashes = Date().timeIntervalSince(since) < CRASH || phase == .starting ? crashes + 1 : 0
    if crashes >= 2 { error = why(); phase = .failed; return }
    phase = .off
    DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in if self?.phase == .off { self?.start() } }
  }

  // 没起来的原因：认得的换成人话，认不得的给最后几行
  private func why() -> String {
    let text = (try? String(contentsOf: LOGS.appendingPathComponent("studio.log"), encoding: .utf8)) ?? ""
    if text.contains("address already in use") { return "另一个程序占着 \(PORT) 端口。关掉它，再点「再试一次」。" }
    if text.contains("No such file or directory") && text.contains("cyber-worker") {
      return "没找到工作室的文件。项目文件夹可能挪走了，在新位置运行一次 uv run cyber-worker desktop。"
    }
    let tail = text.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.suffix(3)
    return tail.isEmpty ? "它刚启动就停了，没留下原因。" : "它刚启动就停了，最后说的是：\n" + tail.joined(separator: "\n")
  }

  // 接口回话了 / 没回话（每次取现状都报一下）
  func heard(_ ok: Bool) {
    if phase == .closing { return }
    if ok { crashes = phase == .up ? crashes : 0; if phase != .failed || portOpen() { phase = .up }; return }
    switch phase {
    case .up: if child == nil && !portOpen() { mine = false; phase = .gone }
    case .starting:
      if Date().timeIntervalSince(since) > UP_WAIT { error = why(); phase = .failed }
      else if child == nil && !portOpen() { phase = .gone }
    default: break
    }
  }

  func retry() { crashes = 0; start() }
  func reopen() { phase = .off; start() }  // 停掉以后没做成别的事：再起来

  // 停掉自己启动的；别人启动的不动。done 在主线程叫
  func stop(_ done: @escaping () -> Void) {
    let pid = child?.processIdentifier ?? orphan
    phase = .closing
    guard mine, pid > 0 else { done(); return }
    kill(pid, SIGINT)
    let began = Date()
    let watch = Timer(timeInterval: 0.2, repeats: true) { [weak self] t in
      let gone = self?.child.map { !$0.isRunning } ?? (kill(pid, 0) != 0)
      if !gone && Date().timeIntervalSince(began) < QUIT_WAIT { return }
      t.invalidate()
      if !gone { kill(pid, SIGKILL) }
      if let f = self?.pidFile { try? FileManager.default.removeItem(at: f) }
      done()
    }
    RunLoop.main.add(watch, forMode: .common)  // 等着退出时主循环不在默认模式，默认模式的计时器不会响
  }
}

// 键盘能进去的无边框面板：菜单栏小卡片
final class CardPanel: NSPanel {
  override var canBecomeKey: Bool { true }
}

final class Desktop: NSObject, NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler, WKNavigationDelegate,
                     UNUserNotificationCenterDelegate {
  var window: NSWindow!
  var page: WKWebView!
  var panel: CardPanel!
  var card: WKWebView!
  var item: NSStatusItem?
  var backend: Backend!
  var data: [String: Any]?                 // /api/desktop 最近一次的回答（存着：下次打开先用旧的名字和头像）
  var perms: [String: Bool] = [:]
  var checking = false
  var asked: Set<String> = []              // 这次打开后点过「去开启」的
  var asking = false                       // 正在取现状
  var lastNotice = -1
  var opened = false                       // 这次启动已经打开过网页
  var ticks = 0
  var quitting = false
  var outside: Any?
  var cardClosed = Date.distantPast

  func applicationDidFinishLaunching(_ n: Notification) {
    if let kept = defaults.data(forKey: "last"), let d = try? JSONSerialization.jsonObject(with: kept) as? [String: Any] {
      data = d
      data?["run"] = nil
      data?["daily"] = nil
    }
    backend = Backend { [weak self] in self?.push() }
    buildMenu()
    buildWindow()
    buildCard()
    applyLook()
    UNUserNotificationCenter.current().delegate = self
    check { [weak self] in
      guard let self else { return }
      let relaunched = CommandLine.arguments.contains("--quiet")
      self.opened = relaunched
      if self.ready && defaults.bool(forKey: "started") { self.backend.start() }
      let quiet = relaunched || (defaults.bool(forKey: "loginQuiet") && self.launchedAtLogin())
      if !quiet || !self.ready { self.showWindow() }
    }
    Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.tick() }
  }

  var ready: Bool { ["ax", "screen", "input"].allSatisfy { perms[$0] == true } }

  func launchedAtLogin() -> Bool {
    let e = NSAppleEventManager.shared().currentAppleEvent
    return e?.eventID == kAEOpenApplication && e?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
  }

  // 打字、复制、⌘W、⌘Q 这些要有菜单才好使
  func buildMenu() {
    let main = NSMenu(), app = NSMenu(), edit = NSMenu(title: "编辑"), win = NSMenu(title: "窗口")
    app.addItem(withTitle: "关于赛博打工人", action: #selector(about), keyEquivalent: "")
    app.addItem(withTitle: "设置…", action: #selector(settings), keyEquivalent: ",")
    app.addItem(.separator())
    app.addItem(withTitle: "隐藏", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
    app.addItem(withTitle: "退出赛博打工人", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    edit.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
    win.addItem(withTitle: "关闭", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    win.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
    for m in [app, edit, win] { let i = NSMenuItem(); i.submenu = m; main.addItem(i) }
    NSApp.mainMenu = main
  }
  @objc func about() { showWindow("about") }
  @objc func settings() { showWindow("general") }

  func webView(_ view: String, _ frame: NSRect) -> WKWebView {
    let cfg = WKWebViewConfiguration()
    cfg.userContentController.add(self, name: "cw")
    let w = WKWebView(frame: frame, configuration: cfg)
    w.autoresizingMask = [.width, .height]
    w.setValue(false, forKey: "drawsBackground")
    w.navigationDelegate = self
    if let url = Bundle.main.url(forResource: "app", withExtension: "html") {
      var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)!
      parts.queryItems = [URLQueryItem(name: "view", value: view), URLQueryItem(name: "os", value: "mac")]
      w.loadFileURL(parts.url!, allowingReadAccessTo: url.deletingLastPathComponent())
    }
    return w
  }

  // 界面进程被系统收掉了：重新装上
  func webViewWebContentProcessDidTerminate(_ w: WKWebView) { w.reload() }

  func buildWindow() {
    let rect = NSRect(x: 0, y: 0, width: 440, height: 560)
    window = NSWindow(contentRect: rect, styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
                      backing: .buffered, defer: false)
    window.title = "赛博打工人"
    window.titlebarAppearsTransparent = true
    window.titleVisibility = .hidden
    window.isReleasedWhenClosed = false
    window.delegate = self
    page = webView("window", rect)
    window.contentView = page
    if !window.setFrameUsingName("main") { window.center() }
    window.setFrameAutosaveName("main")
    window.setContentSize(rect.size)
  }

  // 红绿灯对齐到 52 高的标题栏正中（设计图的位置）：系统默认贴着上边
  func placeLights() {
    let lights = [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton].compactMap { window.standardWindowButton($0) }
    guard let bar = lights.first?.superview, let box = bar.superview else { return }
    box.frame = NSRect(x: 0, y: window.frame.height - BAR_HEIGHT, width: window.frame.width, height: BAR_HEIGHT)
    bar.frame = box.bounds
    for (i, b) in lights.enumerated() {
      b.setFrameOrigin(NSPoint(x: 18 + CGFloat(i) * 20, y: (BAR_HEIGHT - b.frame.height) / 2))
    }
  }
  func windowDidBecomeKey(_ n: Notification) { if n.object as? NSWindow === window { placeLights() } }
  func windowDidResignKey(_ n: Notification) {
    if n.object as? NSWindow === panel { hideCard() } else { placeLights() }
  }
  func windowDidResize(_ n: Notification) { if n.object as? NSWindow === window { placeLights() } }

  func showWindow(_ tab: String? = nil) {
    hideCard()
    if let tab { js(page, "CW.show('\(tab)')") }
    NSApp.activate(ignoringOtherApps: true)
    window.makeKeyAndOrderFront(nil)
    placeLights()
  }

  // 关窗口只是收起来，后台照常干活；再打开应用就回来
  func windowShouldClose(_ w: NSWindow) -> Bool { w.orderOut(nil); return false }
  func applicationShouldHandleReopen(_ a: NSApplication, hasVisibleWindows: Bool) -> Bool { showWindow(); return true }
  func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { false }

  // ---------- 菜单栏小卡片 ----------
  func buildCard() {
    let rect = NSRect(x: 0, y: 0, width: 320, height: 160)
    panel = CardPanel(contentRect: rect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    panel.level = .popUpMenu
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = true
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    panel.delegate = self
    card = webView("card", rect)
    card.wantsLayer = true
    card.layer?.cornerRadius = 14
    card.layer?.masksToBounds = true
    panel.contentView = card
  }

  func syncItem() {
    let want = setting("desktop_menubar", true) && defaults.bool(forKey: "started")
    if want && item == nil {
      item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
      item?.button?.action = #selector(toggleCard)
      item?.button?.target = self
      item?.button?.sendAction(on: [.leftMouseDown, .rightMouseDown])
      item?.button?.setAccessibilityLabel("赛博打工人")
    } else if !want, let i = item {
      hideCard()
      NSStatusBar.system.removeStatusItem(i)
      item = nil
    }
    let face = (data?["portrait"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "🤖"
    if let b = item?.button, b.toolTip != face {
      let text = NSAttributedString(string: face, attributes: [.font: NSFont.systemFont(ofSize: 15)])
      let size = text.size()
      let img = NSImage(size: NSSize(width: 18, height: 18), flipped: false) { r in
        text.draw(at: NSPoint(x: (r.width - size.width) / 2, y: (r.height - size.height) / 2)); return true
      }
      b.image = img
      b.toolTip = face
    }
  }

  @objc func toggleCard() {
    if panel.isVisible { hideCard(); return }
    if Date().timeIntervalSince(cardClosed) < 0.2 { return }  // 点图标时卡片先因失去焦点收起了：这一下就是要收
    refresh()
    placeCard(panel.frame.height)
    panel.makeKeyAndOrderFront(nil)
    item?.button?.highlight(true)
    outside = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in self?.hideCard() }
  }

  func placeCard(_ height: CGFloat) {
    guard let b = item?.button, let w = b.window, let screen = w.screen ?? NSScreen.main else { return }
    let at = w.convertToScreen(b.convert(b.bounds, to: nil))
    let x = min(max(at.midX - 160, screen.visibleFrame.minX + 8), screen.visibleFrame.maxX - 328)
    panel.setFrame(NSRect(x: x, y: at.minY - 6 - height, width: 320, height: height), display: true)
    panel.invalidateShadow()
  }

  func hideCard() {
    guard panel != nil, panel.isVisible else { return }
    panel.orderOut(nil)
    cardClosed = Date()
    item?.button?.highlight(false)
    if let o = outside { NSEvent.removeMonitor(o); outside = nil }
  }

  // ---------- 每秒看一次 ----------
  func tick() {
    ticks += 1
    if quitting { return }
    let looking = window.isVisible || panel.isVisible
    if !ready || (window.isVisible && ticks % 5 == 0) { check(nil) }
    let busy = data?["run"] is [String: Any]
    if backend.phase != .off && (looking || busy || backend.phase != .up || ticks % 5 == 0) { refresh() }
  }

  func check(_ done: (() -> Void)?) {
    if checking { return }
    checking = true
    let p = Process(), out = Pipe()
    p.executableURL = Bundle.main.executableURL
    p.arguments = ["--check"]
    p.standardOutput = out
    p.terminationHandler = { _ in
      let text = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
      UNUserNotificationCenter.current().getNotificationSettings { s in
        DispatchQueue.main.async {
          self.checking = false
          let bits = text.trimmingCharacters(in: .whitespacesAndNewlines).map { $0 == "1" }
          if bits.count == 4 {
            let now = ["ax": bits[0], "screen": bits[1], "input": bits[2], "files": bits[3],
                       "notify": s.authorizationStatus == .authorized, "notify_denied": s.authorizationStatus == .denied]  // 点过不允许的系统不再弹
            if now != self.perms { self.perms = now; self.push() }
          }
          done?()
        }
      }
    }
    do { try p.run() } catch { checking = false; done?() }
  }

  func refresh() {
    if asking { return }
    asking = true
    let able = backend.mine && (PACKAGED || INFO["CWProject"] != nil)  // 不知道项目在哪时 PROJECT 是个人文件夹，绝不能清
    api("GET", "/api/desktop?after=\(lastNotice)&can_reset=\(able)", nil, wait: 5) { [weak self] got, _ in
      guard let self else { return }
      self.asking = false
      let now = got as? [String: Any]
      if able, now?["reset"] as? Bool == true { self.factoryReset(); return }
      if let now {
        self.data = now
        self.notify(now["notices"] as? [[String: Any]] ?? [])
        self.lastNotice = (now["last"] as? NSNumber)?.intValue ?? self.lastNotice
        var keep = now
        keep["notices"] = nil
        if let d = try? JSONSerialization.data(withJSONObject: keep) { defaults.set(d, forKey: "last") }
        self.applySettings()
      }
      let was = self.backend.phase
      self.backend.heard(now != nil)
      if was != .up, self.backend.phase == .up, !self.opened {  // 起来了：按设置打开网页（后台自己重启的不再开）
        self.opened = true
        if self.setting("open_browser", true) { self.open("") }
      }
      self.push()
    }
  }

  func setting(_ key: String, _ none: Bool) -> Bool { (data?["settings"] as? [String: Any])?[key] as? Bool ?? none }

  // 只处理变了的那个开关。was 是空的 = 应用刚打开、不是用户点的：系统里已经拒绝过的就不再提
  var applied: [String: Bool] = [:]
  func applySettings() {
    applyLook()
    syncItem()
    let was = applied
    applied = ["login": setting("desktop_login", false), "tell": setting("desktop_notify", false)]
    if let login = applied["login"], login != was["login"] { applyLogin(login, byHand: !was.isEmpty) }
    if applied["tell"] == true, was["tell"] != true {
      UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { ok, _ in
        DispatchQueue.main.async {
          if !ok && !was.isEmpty { self.toast("系统里还没允许通知，到「权限」那页开启", "info") }
          self.check(nil)
        }
      }
    }
  }

  func applyLogin(_ on: Bool, byHand: Bool) {
    let service = SMAppService.mainApp, path = Bundle.main.bundlePath
    if !byHand && (path.hasPrefix("/Volumes/") || path.contains("/AppTranslocation/")) { return }  // 还在安装包里打开的，装好再设
    do {
      if on && service.status == .requiresApproval {  // 用户在系统设置里关掉了，只能去那里打开
        if byHand { toast("在打开的系统设置里，把「赛博打工人」的开关打开", "info"); SMAppService.openSystemSettingsLoginItems() }
      } else if on && service.status != .enabled { try service.register() }
      if !on && service.status != .notRegistered && service.status != .notFound { try service.unregister() }
    } catch { toast("开机启动没设成：\(error.localizedDescription)", "error") }
  }

  func applyLook() {
    let theme = (data?["settings"] as? [String: Any])?["theme"] as? String ?? "dark"
    let look = theme == "system" ? nil : NSAppearance(named: theme == "light" ? .aqua : .darkAqua)
    if NSApp.appearance?.name != look?.name { NSApp.appearance = look }
    window?.backgroundColor = NSColor(name: nil) { a in
      a.bestMatch(from: [.aqua, .darkAqua]) == .aqua ? NSColor(red: 0.973, green: 0.965, blue: 0.945, alpha: 1)
        : NSColor(red: 0.055, green: 0.059, blue: 0.067, alpha: 1)
    }
  }

  // ---------- 和界面说话 ----------
  func push() {
    syncItem()
    var s: [String: Any] = ["perms": perms, "started": defaults.bool(forKey: "started"), "phase": backend.phase.rawValue,
                            "error": backend.error]
    s["data"] = data ?? NSNull()
    guard let d = try? JSONSerialization.data(withJSONObject: s), let json = String(data: d, encoding: .utf8) else { return }
    js(page, "CW.state(\(json))")
    js(card, "CW.state(\(json))")
  }

  func js(_ w: WKWebView?, _ code: String) { w?.evaluateJavaScript("window.CW && \(code)", completionHandler: nil) }
  func toast(_ text: String, _ kind: String = "") {  // kind：error 出错 / info 接下来怎么做 / 空 = 做完了
    guard let d = try? JSONSerialization.data(withJSONObject: [text, kind]), let j = String(data: d, encoding: .utf8) else { return }
    js(page, "CW.toast(...\(j))")
  }
  func settled(_ key: String = "") { js(page, "CW.settled('\(key)')"); js(card, "CW.settled('\(key)')") }

  func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
    guard let msg = m.body as? [String: Any], let op = msg["op"] as? String else { return }
    switch op {
    case "ready": push()
    case "drag": if let e = NSApp.currentEvent { window.performDrag(with: e) }
    case "size": if let h = msg["height"] as? Double, h > 40, h != panel.frame.height { placeCard(h); if item == nil { panel.setContentSize(NSSize(width: 320, height: h)) } }
    case "grant": grant(msg["which"] as? String ?? "")
    case "begin": defaults.set(true, forKey: "started"); backend.start(); push()
    case "open": hideCard(); open(msg["path"] as? String ?? "")
    case "page": showWindow(msg["tab"] as? String)
    case "retry": backend.retry()
    case "quit": hideCard(); NSApp.terminate(nil)
    case "stop": api("POST", "/api/assistant/stop", [:]) { _, _ in self.refresh() }
    case "set":
      guard let key = msg["key"] as? String, let value = msg["value"] else { return }
      api("PATCH", "/api/settings", [key: value]) { _, err in
        if let err { self.toast(err, "error"); self.settled(key) }
        self.refresh()
      }
    case "run":
      guard let id = msg["id"] as? String else { return }
      api("POST", "/api/commands/run", ["id": id, "args": msg["args"] ?? [:]], wait: 30) { got, err in
        self.settled()
        if let err { self.toast(err, "error") }
        let back = got as? [String: Any]
        if let path = (back?["data"] as? [String: Any])?["open"] as? String { self.open(path) }
        else if msg["tell"] as? Bool == true, let say = back?["say"] as? String, !say.isEmpty { self.toast(say) }
        self.refresh()
      }
    default: break
    }
  }

  func api(_ method: String, _ path: String, _ body: [String: Any]?, wait: Double = 10, _ done: @escaping (Any?, String?) -> Void) {
    var req = URLRequest(url: URL(string: BASE + path)!, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: wait)
    req.httpMethod = method
    if let body {
      req.httpBody = try? JSONSerialization.data(withJSONObject: body)
      req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    }
    URLSession.shared.dataTask(with: req) { d, r, e in
      let got = d.flatMap { try? JSONSerialization.jsonObject(with: $0) }
      let code = (r as? HTTPURLResponse)?.statusCode ?? 0
      let bad = e != nil ? "后台没回话，等一下再试" : code >= 400 ? ((got as? [String: Any])?["detail"] as? String ?? "没做成（\(code)）") : nil
      DispatchQueue.main.async { done(bad == nil ? got : nil, bad) }
    }.resume()
  }

  // 在浏览器里打开工作台：没捏过角色去 /init，有了去 /persona
  func open(_ path: String) {
    let home = (data?["portrait"] as? String ?? "").isEmpty ? "/init" : "/persona?home=1"
    if let url = URL(string: "http://localhost:\(PORT)" + (path.isEmpty ? home : path)) { NSWorkspace.shared.open(url) }
  }

  // ---------- 去开启 ----------
  // 系统问权限的弹窗正开着（它一次只弹一个，登记进列表也是它做的）
  func promptUp() -> Bool {
    let all = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    return all.contains { $0[kCGWindowOwnerName as String] as? String == "universalAccessAuthWarn" }
  }

  func grant(_ which: String) {
    let pane: String
    let waiting = which != "notify" && promptUp()
    switch which {
    case "ax":
      _ = AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
      pane = "com.apple.preference.security?Privacy_Accessibility"
    case "screen":
      CGRequestScreenCaptureAccess()
      // 上面那个不一定会把应用登记进系统的列表，真的去取一次屏幕内容才会
      SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { _, _ in }
      pane = "com.apple.preference.security?Privacy_ScreenCapture"
    case "input":
      IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
      pane = "com.apple.preference.security?Privacy_ListenEvent"
    case "files":  // 这一项系统不弹窗，只能去设置里打开
      _ = canReadAllFiles()
      pane = "com.apple.preference.security?Privacy_AllFiles"
    default:
      UNUserNotificationCenter.current().getNotificationSettings { s in
        if s.authorizationStatus == .notDetermined {
          UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in DispatchQueue.main.async { self.check(nil) } }
        } else if let u = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
          DispatchQueue.main.async { NSWorkspace.shared.open(u) }
        }
      }
      return
    }
    let show = { if let u = URL(string: "x-apple.systempreferences:" + pane) { NSWorkspace.shared.open(u) } }
    if asked.contains(which) {  // 点第二次还没开：多半是列表里没有它，把应用文件亮出来，拖进列表就行
      show()
      NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL])
      toast("列表里没有的话，把「赛博打工人」拖进去", "info")
      return
    }
    asked.insert(which)
    if waiting {
      toast("先点掉屏幕上那个系统弹窗，再来开这一项", "info")
      asked.remove(which)
      return
    }
    // 系统弹窗自己会带去设置页。这边抢着打开设置会把弹窗盖住，它不关，后面几项的弹窗都出不来
    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { if !self.promptUp() { show() } }
  }

  // 数据收进一个文件夹，整个移到废纸篓；中途出错就全部放回原处。
  // 安装包：PROJECT 里全是数据。从源码运行的：代码也在 PROJECT 里，只收名单上的，签名证书留着（换了证书，系统就不认开过的权限）
  func trashData() throws {
    let fm = FileManager.default, box = PROJECT.deletingLastPathComponent().appendingPathComponent("赛博打工人的数据")
    if PACKAGED {
      try fm.moveItem(at: PROJECT, to: box)
      do { try fm.trashItem(at: box, resultingItemURL: nil) } catch { try? fm.moveItem(at: box, to: PROJECT); throw error }
      return
    }
    var names = ["config.toml", "persona.md", ".env"].filter { fm.fileExists(atPath: PROJECT.appendingPathComponent($0).path) }
    names += try fm.contentsOfDirectory(atPath: PROJECT.appendingPathComponent("user_data").path)
      .filter { $0 != "signing" }.map { "user_data/" + $0 }
    try fm.createDirectory(at: box, withIntermediateDirectories: false)
    var moved: [String] = []
    do {
      try fm.createDirectory(at: box.appendingPathComponent("user_data"), withIntermediateDirectories: false)
      for name in names {
        try fm.moveItem(at: PROJECT.appendingPathComponent(name), to: box.appendingPathComponent(name))
        moved.append(name)
      }
      try fm.trashItem(at: box, resultingItemURL: nil)
    } catch {
      var back = true
      for name in moved {
        do { try fm.moveItem(at: box.appendingPathComponent(name), to: PROJECT.appendingPathComponent(name)) } catch { back = false }
      }
      if back { try? fm.removeItem(at: box) }  // 有一样没放回去就留着这个文件夹，里面还有数据
      throw error
    }
  }

  // ---------- 恢复出厂设置 ----------
  // 停掉后台 → 数据移到废纸篓 → 收回系统权限、忘掉自己记的 → 重新打开。数据没移走就什么都不动，照旧用
  func factoryReset() {
    if quitting { return }
    quitting = true  // 不再每秒去问，也不让别处把它退掉
    hideCard()
    backend.stop {
      let fm = FileManager.default
      do { try self.trashData() } catch {
        self.quitting = false
        self.backend.reopen()
        self.showWindow()
        self.toast("没重置成，数据都还在：\(error.localizedDescription)", "error")
        return
      }
      // 助手那个浏览器登录过的网站（cover/browser.swift，系统按程序编号存）
      if let library = fm.urls(for: .libraryDirectory, in: .userDomainMask).first {
        for kind in ["WebKit", "HTTPStorages", "Caches"] {
          try? fm.trashItem(at: library.appendingPathComponent(kind).appendingPathComponent("com.cyberworker.browser"), resultingItemURL: nil)
        }
        try? fm.trashItem(at: library.appendingPathComponent("HTTPStorages/com.cyberworker.browser.binarycookies"), resultingItemURL: nil)
      }
      try? SMAppService.mainApp.unregister()
      let id = Bundle.main.bundleIdentifier ?? "com.cyberworker.desktop"
      let tcc = Process()
      tcc.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
      tcc.arguments = ["reset", "All", id]
      if (try? tcc.run()) != nil { tcc.waitUntilExit() }
      let again = Process()  // 等这个进程退了再打开，不然系统只会把它叫到前面
      again.executableURL = URL(fileURLWithPath: "/bin/sh")
      again.arguments = ["-c", "while kill -0 $0 2>/dev/null; do sleep 0.2; done; exec /usr/bin/open \"$1\"",
                         String(getpid()), Bundle.main.bundlePath]
      try? again.run()
      defaults.removePersistentDomain(forName: id)
      defaults.synchronize()
      tellPage()
      exit(0)
    }
  }

  // ---------- 通知 ----------
  func notify(_ rows: [[String: Any]]) {
    let center = UNUserNotificationCenter.current()
    for row in rows {
      if let gone = row["gone"] as? String { center.removeDeliveredNotifications(withIdentifiers: [gone]); continue }
      guard setting("desktop_notify", false), let text = row["text"] as? String else { continue }
      let lines = text.split(separator: "\n", omittingEmptySubsequences: true).map(String.init)
      let c = UNMutableNotificationContent()
      let asks = row["kind"] as? String == "ask"
      let name = (data?["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "助手"
      c.title = asks ? "\(name)在等你回答" : String((lines.first ?? "").prefix(60))
      c.body = String((asks ? lines : Array(lines.dropFirst())).joined(separator: "\n").prefix(240))
      c.sound = setting("quiet_now", false) ? nil : .default
      let id = row["run"] as? String ?? ""
      center.add(UNNotificationRequest(identifier: id.isEmpty ? UUID().uuidString : id, content: c, trigger: nil))
    }
  }
  func userNotificationCenter(_ c: UNUserNotificationCenter, willPresent n: UNNotification,
                              withCompletionHandler h: @escaping (UNNotificationPresentationOptions) -> Void) { h([.banner, .sound]) }
  func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse,
                              withCompletionHandler h: @escaping () -> Void) { open(""); h() }

  // ---------- 退出：等正在发的推送发完，再停掉自己启动的后台 ----------
  func applicationShouldTerminate(_ a: NSApplication) -> NSApplication.TerminateReply {
    if quitting { return .terminateLater }
    if !backend.mine { return .terminateNow }
    quitting = true
    let began = Date()
    func leave() {
      api("GET", "/api/desktop", nil, wait: 3) { got, _ in
        if (got as? [String: Any])?["sending"] as? Bool == true, Date().timeIntervalSince(began) < SEND_WAIT {
          DispatchQueue.main.asyncAfter(deadline: .now() + 1) { leave() }
          return
        }
        self.backend.stop { NSApp.reply(toApplicationShouldTerminate: true) }
      }
    }
    leave()
    return .terminateLater
  }
}

let app = NSApplication.shared
let desktop = Desktop()
app.delegate = desktop
app.setActivationPolicy(.regular)
app.run()
