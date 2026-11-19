// 后台网页的 macOS 外壳：系统网页引擎（WKWebView）加载网页，把给的脚本放进每一层网页，脚本 report() 的东西按行输出。
// 只管开网页、放脚本、输出；做什么都在脚本里（各平台共用，见 flow/media/headless.py）。
// 网页放在完全透明、压在桌面最底层、不接鼠标、不进截图的窗口里：看不见，但网页算「可见」
// （不放进窗口时 document.visibilityState 是 hidden，不少播放器就不加载视频）。
// 只读公开网页：不带登录状态（不存 Cookie），不点按钮、不填表；有声音的媒体不自动播放，静音的可以。
// 用法：headless 链接 最多等几秒 脚本路径
// 输出：每行一个 JSON（脚本给的对象）；网页标题每变一次再给一行 {"title"}；到时间退出。
import AppKit
import WebKit

let args = CommandLine.arguments
guard args.count > 3, let url = URL(string: args[1]),
      let script = try? String(contentsOfFile: args[3], encoding: .utf8) else { exit(2) }
let limit = Double(args[2]) ?? 15

func emit(_ row: Any) {
  if JSONSerialization.isValidJSONObject(row), let out = try? JSONSerialization.data(withJSONObject: row),
     let line = String(data: out, encoding: .utf8) {
    FileHandle.standardOutput.write((line + "\n").data(using: .utf8)!)
  }
}

final class Report: NSObject, WKScriptMessageHandler {
  func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
    if m.body is [String: Any] { emit(m.body) }
  }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)  // .prohibited 的程序窗口出不来
let cfg = WKWebViewConfiguration()
cfg.websiteDataStore = .nonPersistent()               // 不带、不留登录状态
cfg.mediaTypesRequiringUserActionForPlayback = .audio  // 静音的视频可以自动播放，有声音的不行：不出声
cfg.preferences.javaScriptCanOpenWindowsAutomatically = false
let report = Report()
cfg.userContentController.add(report, name: "cw")
cfg.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: false))
let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1280, height: 800), configuration: cfg)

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

let watch = web.observe(\.title, options: [.new]) { v, _ in
  if let t = v.title, !t.isEmpty { emit(["title": t]) }
}
web.load(URLRequest(url: url))
for (i, at) in [2.0, 4.0, 6.0].enumerated() {  // 往下滚：懒加载的播放器滚到才出来
  DispatchQueue.main.asyncAfter(deadline: .now() + at) {
    web.evaluateJavaScript("window.scrollTo(0, innerHeight * \(i + 1))", completionHandler: nil)
  }
}
DispatchQueue.main.asyncAfter(deadline: .now() + limit) { exit(0) }
_ = watch
app.run()
