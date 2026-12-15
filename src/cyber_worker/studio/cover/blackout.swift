// 黑屏：把每块屏幕的伽马曲线调成全黑；之后有真实的鼠标、键盘输入就恢复并退出。
// 屏幕其实开着、窗口照常在画，所以截屏、录屏、助手在虚拟屏上干活都不受影响。
// 收到 SIGTERM / SIGINT / SIGHUP 也恢复再退出（「恢复屏幕」就是这么做的）。
import CoreGraphics
import Foundation

let startDelay = 1.0   // 不算刚才打开它的那一下点击、按键
let tick: useconds_t = 100_000
let anyInput = CGEventType(rawValue: ~0)!

func displays() -> [CGDirectDisplayID] {
    var ids = [CGDirectDisplayID](repeating: 0, count: 16)
    var n: UInt32 = 0
    CGGetActiveDisplayList(16, &ids, &n)
    return Array(ids.prefix(Int(n)))
}

func black() {
    for d in displays() {
        CGSetDisplayTransferByFormula(d, 0, 0, 1, 0, 0, 1, 0, 0, 1)
    }
}

for sig in [SIGTERM, SIGINT, SIGHUP] {
    signal(sig) { _ in
        CGDisplayRestoreColorSyncSettings()
        exit(0)
    }
}

Thread.sleep(forTimeInterval: startDelay)
let start = Date()
black()
while true {
    usleep(tick)
    let gone = Date().timeIntervalSince(start)
    let idle = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: anyInput)
    if idle < gone { break }
    black()  // 夜览、接上新屏幕会把曲线改回去：一直补
}
CGDisplayRestoreColorSyncSettings()
