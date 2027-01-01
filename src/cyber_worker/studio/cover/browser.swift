// 助手自己的浏览器（agent browser）的 macOS 外壳：系统 WebKit（和 Safari 同一个内核）。
// 界面（标签条、地址栏）是各平台共用的 chrome.html，这里只管窗口、每个标签页一个网页组件，和 chrome.html 开头写的消息。
// 记住登录状态（cookie 等网页数据存在 ~/Library/WebKit/com.cyberworker.browser），不留上次的网页：每次启动从空白页开始，
// 助手做完就退出；不碰用户自己的浏览器。
// 网址由工作室用 `open -g -a 本程序 网址` 交过来（application(_:open:)），在新标签页打开（当前是空白页就用它）。
// 下载（WKDownload）：网页发起的下载（附件、download 属性、本地生成的文件、表单返回的文件）都接住，
// 每个存进 user_data/downloads/.inbox/<编号>/，开始、进度、完成、失败按行写进 .inbox/events.jsonl，工作室读了再挪到该放的地方。
// 抓包：走工作室的本机代理（只给这个浏览器设，不改系统代理），只额外信工作室的根证书；工作室关了就直连。
// 嗅探：每个标签页放进共用的找视频脚本（sniff.js，只看不动），网络请求、接口回答、网页里出现的视频地址也写进同一份记录（op: found）。
import Cocoa
import Network
import WebKit

// 有的网站点「上传」时临时造一个没放进页面的文件框（detached input）：选文件慢几秒它就被垃圾回收，选好的文件没人接。
// 弹窗前先留住它，到下一次选文件为止
let KEEP_FILE_INPUT = """
(() => {
  const P = HTMLInputElement.prototype;
  let kept = null;
  for (const name of ["click", "showPicker"]) {
    const was = P[name];
    if (was) P[name] = function () { if (this.type === "file") kept = this; return was.call(this); };
  }
})()
"""

let SAFARI_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
let CHROME_HEIGHT: CGFloat = 78  // 标签条 38 + 工具栏 40（chrome.html 里的高度）

// ---------- 抓包（docs/network-capture.md）：走工作室的本机代理，只额外信它那张根证书（不装进系统） ----------
// 工作室开着时写 user_data/netcap/proxy.json {port, ca}；端口连得上才用，连不上直连（工作室没开时网页照常能用）。
let CAPTURE_FILE = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
  .appendingPathComponent("netcap/proxy.json")
var captureAnchor: SecCertificate?
var capturePort = 0

func portOpen(_ port: Int) -> Bool {
  let fd = socket(AF_INET, SOCK_STREAM, 0)
  guard fd >= 0 else { return false }
  defer { close(fd) }
  var addr = sockaddr_in()
  addr.sin_family = sa_family_t(AF_INET)
  addr.sin_port = in_port_t(UInt16(port).bigEndian)
  addr.sin_addr.s_addr = inet_addr("127.0.0.1")
  return withUnsafePointer(to: &addr) {
    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 }
  }
}

// 现在该用的代理端口（0 = 直连），顺带读好根证书
func captureSettings() -> Int {
  guard let data = try? Data(contentsOf: CAPTURE_FILE),
        let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
        let port = obj["port"] as? Int, port > 0, portOpen(port) else { return 0 }
  if let path = obj["ca"] as? String, let pem = try? String(contentsOfFile: path, encoding: .utf8) {
    let b64 = pem.components(separatedBy: "\n").filter { !$0.hasPrefix("-----") }.joined()
    if let der = Data(base64Encoded: b64) { captureAnchor = SecCertificateCreateWithData(nil, der as CFData) }
  }
  return captureAnchor == nil ? 0 : port
}

// 给这份网页数据设上 / 去掉代理；返回用的端口
@discardableResult
func applyCapture(_ store: WKWebsiteDataStore) -> Int {
  let port = captureSettings()
  if #available(macOS 14.0, *) {
    if port != capturePort {
      store.proxyConfigurations = port > 0
        ? [ProxyConfiguration(httpCONNECTProxy: .hostPort(host: "127.0.0.1", port: NWEndpoint.Port(rawValue: UInt16(port))!))]
        : []
    }
    capturePort = port
    return port
  }
  return 0
}

// 证书检查：系统照常认；另外认我们的根证书签的（只在走代理时）
func captureTrust(_ c: URLAuthenticationChallenge,
                  _ done: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
  guard c.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
        let trust = c.protectionSpace.serverTrust, capturePort > 0, let anchor = captureAnchor else {
    done(.performDefaultHandling, nil); return
  }
  SecTrustSetAnchorCertificates(trust, [anchor] as CFArray)
  SecTrustSetAnchorCertificatesOnly(trust, false)
  var err: CFError?
  if SecTrustEvaluateWithError(trust, &err) { done(.useCredential, URLCredential(trust: trust)) } else {
    done(.cancelAuthenticationChallenge, nil)
  }
}

final class Tab {
  let id: String
  let web: WKWebView
  var watches: [NSKeyValueObservation] = []
  init(id: String, web: WKWebView) { self.id = id; self.web = web }
}

// 网页要一个文件（automation/io/mac/page_upload.py 交过来）：在 user_data/uploads/<进程号>/ 写一份 request.json，
// 等 answer.json 里的路径。不收 cwbrowser:// 里给的路径：网页自己也能发那种地址，会骗走本机文件
final class FileRequest {
  static let root = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
    .appendingPathComponent("uploads", isDirectory: true)
  static let folder = root.appendingPathComponent("\(getpid())", isDirectory: true)
  let id = UUID().uuidString
  let params: WKOpenPanelParameters
  private(set) weak var web: WKWebView?
  private var done: (([URL]?) -> Void)?
  private var timer: Timer?
  private let request = folder.appendingPathComponent("request.json")
  private let answer = folder.appendingPathComponent("answer.json")

  init?(web: WKWebView, params: WKOpenPanelParameters, done: @escaping ([URL]?) -> Void) {
    (self.web, self.params) = (web, params)
    try? FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
    try? FileManager.default.removeItem(at: answer)
    guard let data = try? JSONSerialization.data(withJSONObject: ["id": id]),
          (try? data.write(to: request, options: .atomic)) != nil else { return nil }
    self.done = done
    timer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in self?.look() }
  }

  private func look() {
    guard let data = try? Data(contentsOf: answer),
          let got = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          got["id"] as? String == id, let paths = got["paths"] as? [String], !paths.isEmpty else { return }
    try? FileManager.default.removeItem(at: answer)  // 先删它再删 request：程序看它还在不在，分清是收下了还是不要了
    release()?(paths.map { URL(fileURLWithPath: $0) })
  }

  // 不再等；网页那边必须回一次、只能回一次，交给拿走的人回
  func release() -> (([URL]?) -> Void)? {
    guard let done else { return nil }
    self.done = nil
    timer?.invalidate()
    try? FileManager.default.removeItem(at: request)
    return done
  }

  func drop() { release()?(nil) }

  // 已经退出的浏览器留下的文件（交给网页的那份）：启动时清掉
  static func sweep() {
    for f in (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? [] {
      if let pid = Int32(f.lastPathComponent), pid > 0, pid == getpid() || (kill(pid, 0) != 0 && errno == ESRCH) {
        try? FileManager.default.removeItem(at: f)
      }
    }
  }
}

// 下载放哪：本程序在 user_data/bin 里，暂存在 user_data/downloads/.inbox
let INBOX = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
  .appendingPathComponent("downloads/.inbox", isDirectory: true)
let DIALOG_CHARS = 1500  // 网页弹的框最多显示这么多字
let PROGRESS_GAP = 0.5  // 进度最多每这么多秒报一次
let SNIFF = (Bundle.main.url(forResource: "sniff", withExtension: "js")).flatMap { try? String(contentsOf: $0, encoding: .utf8) }
let SHARED_SHIM = Bundle.main.url(forResource: "shared_worker_shim", withExtension: "js")
  .flatMap { try? String(contentsOf: $0, encoding: .utf8) }

final class Fetch {
  let id: String
  let download: WKDownload
  var file: URL?
  var watch: NSKeyValueObservation?
  var told = 0.0
  var refused = false  // 服务器回了错误（4xx / 5xx）：已经记成失败，取消时不再记一次
  init(id: String, download: WKDownload) { self.id = id; self.download = download }
}

/// 窗口没激活时的第一下点击也交给网页：助手在后台点，不用先在画面外垫一下。
final class PageView: WKWebView {
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class Browser: NSObject, NSApplicationDelegate, NSWindowDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate,
                     WKDownloadDelegate {
  var window: NSWindow!
  var chrome: WKWebView!
  var area: NSView!          // 网页放在这块（工具栏下面）
  var tabs: [Tab] = []
  var active: Tab?
  var counter = 0
  var pending: [URL] = []
  var started = false
  var back: URL?             // 交给你操作时：「交还给助手」访问这个（工作室的接口）
  let store = WKWebsiteDataStore.default()  // 所有标签页共用一份，存在磁盘上：登录过的下次不用再登
  var fetches: [Fetch] = []

  func applicationDidFinishLaunching(_ n: Notification) {
    window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 820),
                      styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                      backing: .buffered, defer: false)
    window.titlebarAppearsTransparent = true
    window.titleVisibility = .hidden
    // 系统只把鼠标移动交给前台程序的窗口：在后台时自己转给网页，悬停才展开的菜单、提示才出得来
    window.acceptsMouseMovedEvents = true
    NSEvent.addLocalMonitorForEvents(matching: .mouseMoved) { [weak self] event in
      let front = NSWorkspace.shared.frontmostApplication?.processIdentifier == ProcessInfo.processInfo.processIdentifier
      if !front, let web = self?.active?.web { self?.hover(web, event) }
      return event
    }
    window.title = "助手的浏览器"
    window.delegate = self
    let root = NSView(frame: window.contentRect(forFrameRect: window.frame))
    window.contentView = root

    let ui = WKUserContentController()
    ui.add(self, name: "cw")
    let cfg = WKWebViewConfiguration()
    cfg.userContentController = ui
    chrome = WKWebView(frame: NSRect(x: 0, y: root.bounds.height - CHROME_HEIGHT, width: root.bounds.width, height: CHROME_HEIGHT),
                       configuration: cfg)
    chrome.autoresizingMask = [.width, .minYMargin]
    chrome.setValue(false, forKey: "drawsBackground")
    area = NSView(frame: NSRect(x: 0, y: 0, width: root.bounds.width, height: root.bounds.height - CHROME_HEIGHT))
    area.autoresizingMask = [.width, .height]
    root.addSubview(area)
    root.addSubview(chrome)
    if let page = Bundle.main.url(forResource: "chrome", withExtension: "html") {
      var parts = URLComponents(url: page, resolvingAgainstBaseURL: false)!
      parts.queryItems = [URLQueryItem(name: "os", value: "mac")]
      chrome.loadFileURL(parts.url!, allowingReadAccessTo: page.deletingLastPathComponent())
    }
    applyCapture(store)
    Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in  // 工作室重启、关了：跟着换
      guard let self else { return }
      applyCapture(self.store)
    }
    FileRequest.sweep()
    window.center()
    window.orderFront(nil)
    NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in self?.shortcut(e) ?? e }
    started = true
    let first = pending
    pending = []
    if first.isEmpty { newTab(nil) } else { first.forEach { openExternal($0) } }
  }

  func application(_ app: NSApplication, open urls: [URL]) {
    let (orders, pages) = (urls.filter { $0.scheme == "cwbrowser" }, urls.filter { $0.scheme != "cwbrowser" })
    orders.forEach { order($0) }
    if !started { pending += pages; return }
    pages.forEach { openExternal($0) }
  }

  // 工作室发来的指令：cwbrowser://lent?back=…（交给你操作了）、cwbrowser://returned（交还了）、cwbrowser://tidy（收拾标签页）
  func order(_ url: URL) {
    switch url.host {
    case "lent":
      back = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "back" }?.value.flatMap(URL.init)
      chrome?.evaluateJavaScript("CW.lent(true)", completionHandler: nil)
      if let w = wanted, let done = w.release() { openPanel(w.params, done) }  // 网页正等着文件：换成窗口让你选
      wanted = nil
    case "returned":
      back = nil
      chrome?.evaluateJavaScript("CW.lent(false)", completionHandler: nil)
    case "download":  // 用这个浏览器（带着网站的登录状态）下一个地址：再试一次、下页面上找到的地址。
      // 不手动加来源页：网页上的链接常常不带（referrerpolicy），带上反被视频网站拒绝
      let q = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
      if let s = q?.first(where: { $0.name == "url" })?.value, let target = URL(string: s), let web = active?.web ?? tabs.first?.web {
        web.startDownload(using: URLRequest(url: target)) { [weak self] d in self?.adopt(d) }
      }
    case "tidy":  // 一件事做完：只留正在看的那一页，别的标签页关掉（不然越积越多，后台的视频还在放、拖慢新网页）
      tabs.filter { $0 !== active }.forEach { close($0) }
    case "download-stop":
      let id = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == "id" }?.value
      if let f = fetches.first(where: { $0.id == id }) { f.download.cancel { _ in } }
    default: break
    }
  }

  // 你点了「交还给助手」：告诉工作室（它把窗口挪回虚拟屏、助手接着做）
  func handBack() {
    chrome.evaluateJavaScript("CW.lent(false)", completionHandler: nil)
    guard let url = back else { return }
    back = nil
    var req = URLRequest(url: url)
    req.httpMethod = "POST"
    URLSession.shared.dataTask(with: req).resume()
  }

  func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

  // 外面交过来的网址：当前是空白页就在它里面开，否则新标签页（和浏览器打开别的程序里点的链接一样）
  func openExternal(_ url: URL) {
    if let t = active, t.web.url == nil || t.web.url?.absoluteString == "about:blank" { load(url, in: t) } else { newTab(url) }
  }

  // ---------- 标签页 ----------
  func newTab(_ url: URL?) {
    let cfg = WKWebViewConfiguration()
    cfg.websiteDataStore = store
    cfg.preferences.isElementFullscreenEnabled = true
    if let sniff = SNIFF {  // 只看不动：不叫播放器开播
      cfg.userContentController.add(self, name: "cw")
      cfg.userContentController.addUserScript(WKUserScript(source: "window.__cwSniffBrowser = true;\n" + sniff,
                                                           injectionTime: .atDocumentStart, forMainFrameOnly: false))
    }
    if capturePort > 0, let shim = SHARED_SHIM {  // 走抓包代理：子框架的共享后台脚本换成普通的，不然证书被拒
      cfg.userContentController.addUserScript(WKUserScript(source: shim, injectionTime: .atDocumentStart, forMainFrameOnly: false))
    }
    cfg.userContentController.addUserScript(WKUserScript(source: KEEP_FILE_INPUT, injectionTime: .atDocumentStart, forMainFrameOnly: false))
    let web = PageView(frame: area.bounds, configuration: cfg)
    web.autoresizingMask = [.width, .height]
    web.customUserAgent = SAFARI_UA  // 有的网站认不出 WebKit 外壳就给精简版网页
    web.navigationDelegate = self
    web.uiDelegate = self
    web.allowsBackForwardNavigationGestures = true
    counter += 1
    let tab = Tab(id: "t\(counter)", web: web)
    tab.watches = [web.observe(\.title) { [weak self] _, _ in self?.push() },
                   web.observe(\.url) { [weak self] w, _ in self?.forget(w); self?.push() },
                   web.observe(\.isLoading) { [weak self] _, _ in self?.push() },
                   web.observe(\.canGoBack) { [weak self] _, _ in self?.push() },
                   web.observe(\.canGoForward) { [weak self] _, _ in self?.push() }]
    tabs.append(tab)
    select(tab)
    if let url { load(url, in: tab) } else { web.loadHTMLString("<html><body></body></html>", baseURL: URL(string: "about:blank")) }
  }

  /// 后台的鼠标移动交给网页自己的跟踪对象。网页只理活动窗口里的移动：窗口没被点过时，助手先在画面外按一下。
  func hover(_ web: WKWebView, _ event: NSEvent) {
    let move = #selector(NSResponder.mouseMoved(with:))
    let owners = web.trackingAreas.filter { $0.options.contains(.mouseMoved) }.compactMap { $0.owner as? NSObject }
    if let owner = owners.first(where: { $0.responds(to: move) }) { owner.perform(move, with: event) } else { web.mouseMoved(with: event) }
  }

  func select(_ tab: Tab) {
    active?.web.removeFromSuperview()
    active = tab
    tab.web.frame = area.bounds
    area.addSubview(tab.web)
    window.makeFirstResponder(tab.web)
    push()
  }

  func close(_ tab: Tab) {
    guard let i = tabs.firstIndex(where: { $0 === tab }) else { return }
    tab.watches = []
    forget(tab.web)
    tab.web.stopLoading()
    tab.web.removeFromSuperview()
    tabs.remove(at: i)
    if tabs.isEmpty { window.performClose(nil); return }
    if active === tab { select(tabs[min(i, tabs.count - 1)]) } else { push() }
  }

  func load(_ url: URL, in tab: Tab) { tab.web.load(URLRequest(url: url)) }

  // 把标签页的样子交给界面；窗口标题 = 当前网页的标题（助手认窗口、你在直播里看都用得上）
  func push() {
    let list: [[String: Any]] = tabs.map { t in
      ["id": t.id, "title": t.web.title ?? "", "url": t.web.url?.absoluteString ?? "", "loading": t.web.isLoading]
    }
    let state: [String: Any] = ["tabs": list, "active": active?.id ?? "",
                                "canBack": active?.web.canGoBack ?? false, "canForward": active?.web.canGoForward ?? false]
    let title = active?.web.title ?? ""
    window.title = title.isEmpty ? "助手的浏览器" : title
    guard let data = try? JSONSerialization.data(withJSONObject: state), let json = String(data: data, encoding: .utf8) else { return }
    chrome.evaluateJavaScript("window.CW && CW.state(\(json))", completionHandler: nil)
  }

  // ---------- 界面发来的消息（chrome.html 开头的约定） ----------
  func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
    if m.webView !== chrome {  // 网页里的嗅探脚本报的视频地址
      if let row = m.body as? [String: Any], let found = row["url"] as? String {
        note(["op": "found", "url": found, "how": row["how"] as? String ?? "", "page": row["page"] as? String ?? ""])
      }
      return
    }
    guard let msg = m.body as? [String: Any], let op = msg["op"] as? String else { return }
    let tab = (msg["tab"] as? String).flatMap { id in tabs.first { $0.id == id } }
    switch op {
    case "ready": push(); if back != nil { chrome.evaluateJavaScript("CW.lent(true)", completionHandler: nil) }
    case "handback": handBack()
    case "go": if let s = msg["url"] as? String, let url = URL(string: s), let t = active { load(url, in: t); window.makeFirstResponder(t.web) }
    case "back": active?.web.goBack()
    case "forward": active?.web.goForward()
    case "reload": active?.web.reload()
    case "stop": active?.web.stopLoading()
    case "new": newTab(nil); chrome.evaluateJavaScript("CW.focusAddress()", completionHandler: nil)
    case "select": if let tab { select(tab) }
    case "close": if let tab { close(tab) }
    default: break
    }
  }

  // ---------- 网页 ----------
  // 链接要开新窗口（target=_blank、window.open）：开一个新标签页，切过去（和 Chrome 一样）
  func webView(_ w: WKWebView, createWebViewWith c: WKWebViewConfiguration, for action: WKNavigationAction,
               windowFeatures: WKWindowFeatures) -> WKWebView? {
    newTab(action.request.url)
    return nil
  }

  // ---------- 下载（和浏览器一样的规矩） ----------
  // 链接带 download 属性、网页自己生成的文件：在点的那一下就说要下载
  func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
    decisionHandler(a.shouldPerformDownload ? .download : .allow)
  }

  // 服务器说是附件（Content-Disposition: attachment）、或者是显示不了的内容：下载
  func webView(_ w: WKWebView, decidePolicyFor r: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
    let disposition = (r.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
    let attached = disposition.trimmingCharacters(in: .whitespaces).lowercased().hasPrefix("attachment")
    decisionHandler(attached || !r.canShowMIMEType ? .download : .allow)
  }

  func webView(_ w: WKWebView, navigationAction a: WKNavigationAction, didBecome d: WKDownload) { adopt(d) }
  func webView(_ w: WKWebView, navigationResponse r: WKNavigationResponse, didBecome d: WKDownload) { adopt(d) }

  func adopt(_ d: WKDownload) {
    let f = Fetch(id: UUID().uuidString.prefix(8).lowercased(), download: d)
    fetches.append(f)
    d.delegate = self
  }

  func fetch(_ d: WKDownload) -> Fetch? { fetches.first { $0.download === d } }

  func note(_ row: [String: Any]) {
    var line = row
    line["at"] = Date().timeIntervalSince1970
    guard let data = try? JSONSerialization.data(withJSONObject: line), var text = String(data: data, encoding: .utf8) else { return }
    text += "\n"
    let log = INBOX.appendingPathComponent("events.jsonl")
    try? FileManager.default.createDirectory(at: INBOX, withIntermediateDirectories: true)
    if let h = try? FileHandle(forWritingTo: log) {
      h.seekToEndOfFile(); h.write(text.data(using: .utf8)!); try? h.close()
    } else {
      try? text.data(using: .utf8)!.write(to: log)
    }
  }

  func download(_ d: WKDownload, decideDestinationUsing r: URLResponse, suggestedFilename name: String,
                completionHandler: @escaping (URL?) -> Void) {
    guard let f = fetch(d) else { completionHandler(nil); return }
    if let h = r as? HTTPURLResponse, h.statusCode >= 400 {  // 服务器拒绝、找不到：回来的是错误页，不是文件
      f.refused = true
      note(["op": "start", "id": f.id, "name": name, "url": d.originalRequest?.url?.absoluteString ?? "",
            "page": d.webView?.url?.absoluteString ?? "", "mime": r.mimeType ?? "", "size": -1])
      note(["op": "fail", "id": f.id, "error": "HTTP \(h.statusCode)"])
      completionHandler(nil)
      return
    }
    let dir = INBOX.appendingPathComponent(f.id, isDirectory: true)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let safe = name.replacingOccurrences(of: "/", with: "-").isEmpty ? "download" : name.replacingOccurrences(of: "/", with: "-")
    let to = dir.appendingPathComponent(safe)
    f.file = to
    let page = d.webView?.url?.absoluteString ?? ""
    note(["op": "start", "id": f.id, "name": safe, "url": d.originalRequest?.url?.absoluteString ?? "", "page": page,
          "title": d.webView?.title ?? "", "mime": r.mimeType ?? "", "size": r.expectedContentLength])
    f.watch = d.progress.observe(\.completedUnitCount) { [weak self] p, _ in
      DispatchQueue.main.async {
        guard let self, Date().timeIntervalSince1970 - f.told >= PROGRESS_GAP else { return }
        f.told = Date().timeIntervalSince1970
        self.note(["op": "progress", "id": f.id, "got": p.completedUnitCount, "size": p.totalUnitCount])
      }
    }
    completionHandler(to)
  }

  func downloadDidFinish(_ d: WKDownload) {
    guard let f = fetch(d) else { return }
    f.watch = nil
    let size = (try? FileManager.default.attributesOfItem(atPath: f.file?.path ?? "")[.size] as? Int) ?? 0
    note(["op": "done", "id": f.id, "path": f.file?.path ?? "", "got": size])
    fetches.removeAll { $0 === f }
  }

  func download(_ d: WKDownload, didFailWithError e: Error, resumeData: Data?) {
    guard let f = fetch(d) else { return }
    f.watch = nil
    let stopped = (e as NSError).code == NSURLErrorCancelled
    if !f.refused { note(["op": stopped ? "stopped" : "fail", "id": f.id, "error": e.localizedDescription]) }
    fetches.removeAll { $0 === f }
  }

  func webView(_ w: WKWebView, didReceive c: URLAuthenticationChallenge,
               completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
    captureTrust(c, completionHandler)
  }

  // 网页自己关自己（window.close）：关这个标签页
  func webViewDidClose(_ w: WKWebView) { if let t = tabs.first(where: { $0.web === w }) { close(t) } }

  // 网页自己弹的框（alert / confirm / prompt）：挂在窗口上的对话框，写什么、选哪个，助手和你都看得到、点得到
  func ask(_ w: WKWebView, _ message: String, cancel: Bool, field: NSTextField? = nil, done: @escaping (Bool) -> Void) {
    if let t = tabs.first(where: { $0.web === w }), t !== active { select(t) }
    let box = NSAlert()
    box.messageText = w.url?.host.map { "\($0) 上的网页说" } ?? "网页说"
    box.informativeText = String(message.prefix(DIALOG_CHARS))
    box.addButton(withTitle: "确定")
    if cancel { box.addButton(withTitle: "取消") }
    if let field { box.accessoryView = field; box.window.initialFirstResponder = field }
    box.window.setAccessibilityIdentifier("web-dialog")  // 助手靠它认出是网页弹的框，只读它（网页这时停着）
    box.beginSheetModal(for: window) { done($0 == .alertFirstButtonReturn) }
  }

  func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo,
               completionHandler: @escaping () -> Void) { ask(w, m, cancel: false) { _ in completionHandler() } }

  func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo,
               completionHandler: @escaping (Bool) -> Void) { ask(w, m, cancel: true, done: completionHandler) }

  func webView(_ w: WKWebView, runJavaScriptTextInputPanelWithPrompt m: String, defaultText: String?,
               initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
    let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 260, height: 24))
    field.stringValue = defaultText ?? ""
    ask(w, m, cancel: true, field: field) { completionHandler($0 ? field.stringValue : nil) }
  }

  // 网页上点了「上传」：助手在用时不弹窗口，等程序把文件交过来（FileRequest）；你接手时是系统的选文件窗口
  func webView(_ w: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame f: WKFrameInfo,
               completionHandler: @escaping ([URL]?) -> Void) {
    wanted?.drop()
    wanted = nil
    if back == nil { wanted = FileRequest(web: w, params: p, done: completionHandler) }
    if wanted == nil { openPanel(p, completionHandler) }  // 你在操作，或者文件夹写不了
  }

  // 网页换了一页：上一页要的文件不用给了
  func webView(_ w: WKWebView, didCommit n: WKNavigation!) { forget(w) }

  func forget(_ w: WKWebView) {
    guard let old = wanted, old.web === w else { return }
    wanted = nil
    old.drop()
  }

  func openPanel(_ p: WKOpenPanelParameters, _ completionHandler: @escaping ([URL]?) -> Void) {
    let panel = NSOpenPanel()
    panel.allowsMultipleSelection = p.allowsMultipleSelection
    panel.canChooseDirectories = p.allowsDirectories
    panel.canChooseFiles = true
    panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
  }

  // ---------- 快捷键（和 Chrome 一样） ----------
  var lastShortcut: TimeInterval = 0
  var wanted: FileRequest?  // 网页正在等的那个文件

  func edit(_ action: Selector, _ e: NSEvent) -> NSEvent? {
    window.firstResponder?.tryToPerform(action, with: nil) == true ? nil : e
  }

  func shortcut(_ e: NSEvent) -> NSEvent? {
    guard e.modifierFlags.contains(.command) else { return e }
    if e.timestamp == lastShortcut { return nil }  // 后台时同一下按键会被送来两遍：只做一次（不然粘贴会贴两份）
    lastShortcut = e.timestamp
    switch e.charactersIgnoringModifiers {
    case "l": chrome.evaluateJavaScript("CW.focusAddress()", completionHandler: nil); window.makeFirstResponder(chrome); return nil
    case "t": newTab(nil); window.makeFirstResponder(chrome); chrome.evaluateJavaScript("CW.focusAddress()", completionHandler: nil); return nil
    case "w": if let t = active { close(t) }; return nil
    case "[": active?.web.goBack(); return nil
    case "]": active?.web.goForward(); return nil
    case "r": active?.web.reload(); return nil
    // 没有菜单栏的程序不会自己认编辑快捷键：直接交给正有焦点的网页 / 地址栏
    case "v": return edit(#selector(NSText.paste(_:)), e)
    case "c": return edit(#selector(NSText.copy(_:)), e)
    case "x": return edit(#selector(NSText.cut(_:)), e)
    case "a": return edit(#selector(NSText.selectAll(_:)), e)
    case "z": return edit(Selector(("undo:")), e)
    case "Z": return edit(Selector(("redo:")), e)
    default: return e
    }
  }
}

// 智能标点、自动更正（smart punctuation）一律关掉，和 Chrome 一样：网页自己插进输入框的字也会被改（-- 变成 —），
// 网站就认不出自己写的那一行，比如上传占位换不成图。要在第一个网页建好之前设
for key in ["WebAutomaticDashSubstitutionEnabled", "WebAutomaticQuoteSubstitutionEnabled",
            "WebAutomaticTextReplacementEnabled", "WebAutomaticSpellingCorrectionEnabled"] {
  UserDefaults.standard.set(false, forKey: key)
}

let app = NSApplication.shared
let browser = Browser()
app.delegate = browser
app.setActivationPolicy(.accessory)  // 不在程序坞里多一个图标；窗口照常能看、能操作
app.run()
