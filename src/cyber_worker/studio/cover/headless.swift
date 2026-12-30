// 后台网页的 macOS 外壳：系统网页引擎（WKWebView）加载网页，把给的脚本放进每一层网页，脚本 report() 的东西按行输出。
// 只管开网页、放脚本、输出；做什么都在脚本里（各平台共用，见 automation/media/headless.py）。
// 网页放在完全透明、压在桌面最底层、不接鼠标、不进截图的窗口里：看不见，但网页算「可见」
// （不放进窗口时 document.visibilityState 是 hidden，不少播放器就不加载视频）。
// 只读公开网页：不带登录状态（不存 Cookie），不点按钮、不填表；有声音的媒体不自动播放，静音的可以。
// 用法：headless 链接 最多等几秒 脚本路径 [截图存到哪]
// 输出：每行一个 JSON（脚本给的对象）；网页标题每变一次再给一行 {"title"}；到时间退出。
// 给了截图路径：网页报 {"snap": {x, y, w, h}} 时截这一块存成 PNG（按 3 倍画），报 {"snapped": 路径} 后退出。
import AppKit
import Network
import WebKit

let args = CommandLine.arguments
guard args.count > 3, let url = URL(string: args[1]),
      let script = try? String(contentsOfFile: args[3], encoding: .utf8) else { exit(2) }
let limit = Double(args[2]) ?? 15
let snapTo = args.count > 4 ? args[4] : ""
var snapper: (([String: Any]) -> Void)?
let SNAP_SCALE: CGFloat = CGFloat(Double(ProcessInfo.processInfo.environment["CW_SNAP_SCALE"] ?? "") ?? 3)  // 整页长图用 1

func emit(_ row: Any) {
  if JSONSerialization.isValidJSONObject(row), let out = try? JSONSerialization.data(withJSONObject: row),
     let line = String(data: out, encoding: .utf8) {
    FileHandle.standardOutput.write((line + "\n").data(using: .utf8)!)
  }
}

final class Report: NSObject, WKScriptMessageHandler {
  func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
    guard let row = m.body as? [String: Any] else { return }
    if !snapTo.isEmpty, let box = row["snap"] as? [String: Any] { snapper?(box); return }
    emit(row)
  }
}

// ---------- 抓包（docs/network-capture.md）：走工作室的本机代理，只额外信它那张根证书（不装进系统） ----------
// 工作室开着时写 user_data/netcap/proxy.json {port, ca}；端口连得上才用，连不上直连（工作室没开时网页照常能用）。
let CAPTURE_FILE = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
  .appendingPathComponent("netcap/proxy.json")
var captureAnchor: SecCertificate?
var capturePort = 0
let SHARED_SHIM = Bundle.main.url(forResource: "shared_worker_shim", withExtension: "js")
  .flatMap { try? String(contentsOf: $0, encoding: .utf8) }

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

final class Trust: NSObject, WKNavigationDelegate {
  func webView(_ w: WKWebView, didReceive c: URLAuthenticationChallenge,
               completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
    captureTrust(c, completionHandler)
  }
}
let trust = Trust()

let app = NSApplication.shared
app.setActivationPolicy(.accessory)  // .prohibited 的程序窗口出不来
let cfg = WKWebViewConfiguration()
let dataStore = WKWebsiteDataStore.nonPersistent()
applyCapture(dataStore)                                // 工作室开着就经过抓包代理
cfg.websiteDataStore = dataStore                       // 不带、不留登录状态
cfg.mediaTypesRequiringUserActionForPlayback = .audio  // 静音的视频可以自动播放，有声音的不行：不出声
cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
let report = Report()
cfg.userContentController.add(report, name: "cw")
cfg.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
if capturePort > 0, let shim = SHARED_SHIM {  // 走抓包代理：子框架的共享后台脚本换成普通的，不然证书被拒
  cfg.userContentController.addUserScript(WKUserScript(source: shim, injectionTime: .atDocumentStart, forMainFrameOnly: false))
}
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 800), configuration: cfg)
web.navigationDelegate = trust

let screenFrame = NSScreen.main?.frame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
let host = NSWindow(contentRect: NSRect(x: screenFrame.minX, y: screenFrame.minY, width: 1280, height: 800),
                    styleMask: .borderless, backing: .buffered, defer: false)
host.contentView = web
host.alphaValue = 0
host.ignoresMouseEvents = true
host.hasShadow = false
host.sharingType = .none
host.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopWindow)) - 1)
host.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle, .transient]
host.orderFrontRegardless()
web.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"

// 截图：网页先撑到放得下这一块，排好版再截
snapper = { box in
  let num = { (k: String) -> CGFloat in CGFloat((box[k] as? NSNumber)?.doubleValue ?? 0) }
  let rect = NSRect(x: num("x"), y: num("y"), width: max(1, num("w")), height: max(1, num("h")))
  let size = NSSize(width: max(1280, rect.maxX), height: max(800, rect.maxY))
  host.setContentSize(size)
  web.frame = NSRect(origin: .zero, size: size)
  DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
    let conf = WKSnapshotConfiguration()
    conf.rect = rect
    conf.afterScreenUpdates = true
    conf.snapshotWidth = NSNumber(value: Double(rect.width * SNAP_SCALE))  // 手机上看：按 3 倍画，不糊
    web.takeSnapshot(with: conf) { image, _ in
      guard let image, let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil),
            let png = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:]),
            (try? png.write(to: URL(fileURLWithPath: snapTo))) != nil else {
        emit(["error": "snapshot failed"]); exit(1)
      }
      emit(["snapped": snapTo]); exit(0)
    }
  }
}

let watch = web.observe(\.title, options: [.new]) { v, _ in
  if let t = v.title, !t.isEmpty { emit(["title": t]) }
}
web.load(URLRequest(url: url))
for (i, at) in (snapTo.isEmpty ? [2.0, 4.0, 6.0] : []).enumerated() {  // 往下滚：懒加载的播放器滚到才出来（截图时不滚）
  DispatchQueue.main.asyncAfter(deadline: .now() + at) {
    web.evaluateJavaScript("window.scrollTo(0, innerHeight * \(i + 1))", completionHandler: nil)
  }
}
DispatchQueue.main.asyncAfter(deadline: .now() + limit) { exit(0) }
_ = watch
app.run()
