// 项目自带小游戏的程序外壳：一个窗口，里面用网页视图打开 Contents/Resources/index.html。
// 窗口标题取 CFBundleDisplayName，内容大小取 Info.plist 里的 CWContentWidth / CWContentHeight。
// 由 games/__init__.py 用 swiftc 编译，每个游戏一份。
import Cocoa
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    var window: NSWindow!

    func applicationDidFinishLaunching(_ notification: Notification) {
        let info = Bundle.main.infoDictionary ?? [:]
        let menu = NSMenu(), item = NSMenuItem(), sub = NSMenu()  // 只要一个「退出」，⌘Q 能用
        sub.addItem(NSMenuItem(title: "退出", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        item.submenu = sub
        menu.addItem(item)
        NSApp.mainMenu = menu
        let width = (info["CWContentWidth"] as? NSNumber)?.doubleValue ?? 600
        let height = (info["CWContentHeight"] as? NSNumber)?.doubleValue ?? 520
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height),
                          styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = (info["CFBundleDisplayName"] as? String) ?? "游戏"
        let web = WKWebView(frame: window.contentView!.bounds)
        web.autoresizingMask = [.width, .height]
        window.contentView = web
        if let page = Bundle.main.url(forResource: "index", withExtension: "html") {
            web.loadFileURL(page, allowingReadAccessTo: page.deletingLastPathComponent())
        }
        window.center()
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(web)  // 一打开方向键就能用
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window?.makeKeyAndOrderFront(nil)
        return true
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
