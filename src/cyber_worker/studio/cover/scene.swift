// 直播场景窗口（同 OBS 的浏览器源）：在一块专用虚拟屏上铺满一个只读网页（工作室的 /scene），录像和推流抓这块屏。
// 不抢焦点（不激活、不进程序坞）、不接鼠标；关掉 App Nap，屏幕外也按正常帧率渲染。父进程（工作室）没了就自己退出。
// 参数：1 = 页面地址，2 = 显示器 id（CGDirectDisplayID），3 = 可选的 JSON 文件（页面的 localStorage；读完就删）。
// 由 cover/__init__.py 用 swiftc 编译。
import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var displayID: UInt32 = 0
    var url: URL!
    var activity: NSObjectProtocol?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        guard args.count > 2, let u = URL(string: args[1]), let id = UInt32(args[2]) else { NSApp.terminate(nil); return }
        url = u
        displayID = id
        activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .latencyCritical], reason: "live scene rendering")

        let content = WKUserContentController()
        if args.count > 3, let data = FileManager.default.contents(atPath: args[3]),
           let json = String(data: data, encoding: .utf8) {
            try? FileManager.default.removeItem(atPath: args[3])
            let seed = "try{const s=\(json);for(const k in s)localStorage.setItem(k,s[k]);}catch(e){}"
            content.addUserScript(WKUserScript(source: seed, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        let config = WKWebViewConfiguration()
        config.userContentController = content
        config.mediaTypesRequiringUserActionForPlayback = []
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 720), styleMask: [.borderless],
                          backing: .buffered, defer: false)
        window.backgroundColor = .black
        window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.mainMenuWindow)) + 1)  // 盖住这块屏自己的菜单栏
        window.ignoresMouseEvents = true
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        window.contentView = web
        placeWhenReady(tries: 50)
        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
        // 工作室没了（被强退、崩了）：这个窗口不留在那块屏上
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { _ in
            if getppid() == 1 { NSApp.terminate(nil) }
        }
    }

    func screen() -> NSScreen? {
        let key = NSDeviceDescriptionKey("NSScreenNumber")
        return NSScreen.screens.first { ($0.deviceDescription[key] as? NSNumber)?.uint32Value == displayID }
    }

    // 虚拟屏刚建好时系统要一会儿才把它排进屏幕列表：等它出现再铺上去
    func placeWhenReady(tries: Int) {
        if let s = screen() {
            window.setFrame(s.frame, display: true)
            window.orderFrontRegardless()
            if web.url == nil { web.load(URLRequest(url: url)) }
            return
        }
        if tries <= 0 { NSApp.terminate(nil); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.placeWhenReady(tries: tries - 1) }
    }

    // 显示器变了（别的虚拟屏开了、关了）：系统重排以后工作室还会再把各块屏放回原位，通知来的时候位置可能还是中间状态。
    // 所以马上对一次，过一会儿再对几次，最后一定停在自己那块屏上（不然会盖到别的帮手的屏上）
    @objc func screensChanged(_ note: Notification) {
        refit()
        for delay in [0.3, 1.0, 2.0] { DispatchQueue.main.asyncAfter(deadline: .now() + delay) { self.refit() } }
    }

    func refit() {
        if let s = screen() {
            if window.frame != s.frame { window.setFrame(s.frame, display: true) }
        } else { NSApp.terminate(nil) }
    }

    // 工作室重启、页面暂时打不开：过一会儿再加载，不关窗口
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { webView.load(URLRequest(url: self.url)) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.load(URLRequest(url: url))
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
