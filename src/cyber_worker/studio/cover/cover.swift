// macOS 上的全屏：一个盖满屏幕的无边框窗口，里面用网页视图打开工作室的全屏页面。
// 不用系统全屏：系统全屏是单独的桌面空间，那时后台打开的程序读不到窗口，助手就没法把它搬到虚拟屏上。
// 参数：1 = 页面地址，2 = 可选的 JSON 文件（页面的 localStorage，网页视图和浏览器不共用存储；读完就删）。
// 由 cover/__init__.py 用 swiftc 编译。
import Cocoa
import WebKit

final class CoverWindow: NSWindow {
    override var canBecomeKey: Bool { true }  // 无边框窗口默认不收键盘
    override var canBecomeMain: Bool { true }
}

// 窗口盖满整块屏幕（刘海两边也是黑的），网页让开刘海：刘海屏顶上那一条放不下东西
final class CoverView: NSView {
    let web: WKWebView
    var topInset: CGFloat = 0 { didSet { needsLayout = true } }

    init(web: WKWebView) {
        self.web = web
        super.init(frame: .zero)
        wantsLayer = true
        layer?.backgroundColor = NSColor.black.cgColor
        addSubview(web)
    }

    required init?(coder: NSCoder) { nil }

    override func layout() {
        super.layout()
        web.frame = NSRect(x: 0, y: 0, width: bounds.width, height: max(0, bounds.height - topInset))
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    var window: CoverWindow!
    var cover: CoverView!
    var previous: NSRunningApplication?
    var screenID: NSNumber?  // 盖的是哪块屏幕：分辨率变了、插拔显示器后按它重新铺满

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        guard args.count > 1, let url = URL(string: args[1]) else { NSApp.terminate(nil); return }
        let me = ProcessInfo.processInfo.processIdentifier
        for other in NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
        where other.processIdentifier != me {
            other.terminate()  // 只留一个
        }
        previous = NSWorkspace.shared.frontmostApplication
        buildMenu()

        let content = WKUserContentController()
        content.add(self, name: "cover")
        if args.count > 2, let data = FileManager.default.contents(atPath: args[2]),
           let json = String(data: data, encoding: .utf8) {
            try? FileManager.default.removeItem(atPath: args[2])
            let seed = "try{const s=\(json);for(const k in s)localStorage.setItem(k,s[k]);}catch(e){}"
            content.addUserScript(WKUserScript(source: seed, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        let config = WKWebViewConfiguration()
        config.userContentController = content

        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens[0]
        screenID = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber
        window = CoverWindow(contentRect: screen.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.mainMenuWindow)) + 1)  // 盖住菜单栏和程序坞
        window.collectionBehavior = [.fullScreenAuxiliary]
        window.backgroundColor = .black
        window.isReleasedWhenClosed = false
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // 页面没画出来之前是黑的，不闪白
        cover = CoverView(web: web)
        window.contentView = cover
        fit(screen)
        web.load(URLRequest(url: url))
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(web)
        NSApp.activate(ignoringOtherApps: true)
        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
    }

    func fit(_ screen: NSScreen) {
        window.setFrame(screen.frame, display: true)
        cover.topInset = screen.safeAreaInsets.top
    }

    // 分辨率变了、插拔了显示器：还盖原来那块屏幕；它被拔掉了就盖主屏
    @objc func screensChanged(_ note: Notification) {
        let key = NSDeviceDescriptionKey("NSScreenNumber")
        let same = NSScreen.screens.first { ($0.deviceDescription[key] as? NSNumber) == screenID }
        guard let screen = same ?? NSScreen.main ?? NSScreen.screens.first else { return }
        screenID = screen.deviceDescription[key] as? NSNumber
        fit(screen)
    }

    // 只要编辑和退出：⌘C / ⌘V 在输入框里能用，⌘Q / ⌘W 关掉
    func buildMenu() {
        let menu = NSMenu()
        let appItem = NSMenuItem(), appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "退出全屏", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        appMenu.addItem(NSMenuItem(title: "关闭", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "w"))
        appItem.submenu = appMenu
        menu.addItem(appItem)
        let editItem = NSMenuItem(), edit = NSMenu(title: "编辑")
        edit.addItem(NSMenuItem(title: "撤销", action: Selector(("undo:")), keyEquivalent: "z"))
        edit.addItem(NSMenuItem(title: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        edit.addItem(NSMenuItem(title: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        edit.addItem(NSMenuItem(title: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        edit.addItem(NSMenuItem(title: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editItem.submenu = edit
        menu.addItem(editItem)
        NSApp.mainMenu = menu
    }

    // 页面退出全屏时发 "close"
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if (message.body as? String) == "close" { NSApp.terminate(nil) }
    }

    // 工作室没开着、页面打不开：直接关，不留一块黑屏
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        previous?.activate()  // 回到点全屏之前的程序（浏览器）
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)  // 不进程序坞
app.run()
