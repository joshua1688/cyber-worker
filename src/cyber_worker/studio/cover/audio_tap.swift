// 按程序抓声音（Core Audio process tap，macOS 14.2 起）：任何进程都行，命令行程序也行（投屏 scrcpy 就是）。
// 用法：audiotap <名单文件> <输出管道> <父进程 pid>。名单文件里是一行行进程号（这个帮手屏幕上的程序），
// 父进程随时改写它；这边每半秒对一次：进程本身、或系统记的「负责它的进程」在名单里的都收进来
// （网页的声音由浏览器的媒体辅助进程 com.apple.WebKit.GPU / 浏览器 helper 放，负责它的是浏览器）。
// 录系统声音的权限只给带用途说明的 .app，所以由系统（open）启动它，声音写进父进程开好的命名管道。
// 先写一行 JSON {"rate": 采样率}，之后每段声音一个包：
//   8 字节 double 小端（第一个采样的时刻，秒，和 Python 的 time.monotonic 同一个钟）
//   4 字节 uint32 小端（帧数 n），然后 n × 2 个 int16 小端（立体声交错）。
// 第四个参数写 muted：只录不放，录的时候这些程序不从喇叭出声（听语音消息），名单也看得更勤，开头不漏。
// 父进程走了就退出。出错写一行 JSON {"error": …} 进管道、退出码非 0。
import AudioToolbox
import CoreAudio
import Foundation

let args = CommandLine.arguments
guard args.count >= 4, let parent = pid_t(args[3]),
      let out = FileHandle(forWritingAtPath: args[2]) else { exit(2) }
let listPath = args[1]
let muted = args.count > 4 && args[4] == "muted"

func fail(_ text: String) -> Never {
    out.write("{\"error\": \"\(text)\"}\n".data(using: .utf8)!)
    exit(1)
}

guard #available(macOS 14.2, *) else { fail("要 macOS 14.2 或更新") }

@_silgen_name("responsibility_get_pid_responsible_for_pid") func responsible(_ pid: pid_t) -> pid_t

func owners() -> Set<pid_t> {
    if let pid = pid_t(listPath) { return [pid] }  // 老用法：直接给一个进程号
    let text = (try? String(contentsOfFile: listPath, encoding: .utf8)) ?? ""
    return Set(text.split(whereSeparator: \.isNewline).compactMap { pid_t($0.trimmingCharacters(in: .whitespaces)) })
}

func global(_ sel: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
}

/// 系统里有声音对象的进程里，属于名单上程序的那些（按 pid 排好，好比较）。
func matching(_ wanted: Set<pid_t>) -> [AudioObjectID] {
    var addr = global(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    let system = AudioObjectID(kAudioObjectSystemObject)
    guard AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &ids) == noErr else { return [] }
    var found: [(pid_t, AudioObjectID)] = []
    for id in ids {
        var pid: pid_t = -1
        var pidSize = UInt32(MemoryLayout<pid_t>.size)
        var pa = global(kAudioProcessPropertyPID)
        guard AudioObjectGetPropertyData(id, &pa, 0, nil, &pidSize, &pid) == noErr, pid > 0 else { continue }
        if wanted.contains(pid) || wanted.contains(responsible(pid)) { found.append((pid, id)) }
    }
    return found.sorted { $0.0 < $1.0 }.map { $0.1 }
}

var addr = global(kAudioTapPropertyFormat)
var size = UInt32(0)
var current = matching(owners())
let tap = CATapDescription(stereoMixdownOfProcesses: current)
tap.uuid = UUID()
tap.muteBehavior = muted ? .mutedWhenTapped : .unmuted  // 平时只是旁听：你照常听得到
tap.isPrivate = true
var tapID = AudioObjectID(kAudioObjectUnknown)
if AudioHardwareCreateProcessTap(tap, &tapID) != noErr { fail("建不了声音旁听（可能没有录音权限）") }

let device: [String: Any] = [
    kAudioAggregateDeviceNameKey: "cyber-worker tap",
    kAudioAggregateDeviceUIDKey: UUID().uuidString,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceTapAutoStartKey: true,
    kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: tap.uuid.uuidString]],
]
var aggregate = AudioObjectID(kAudioObjectUnknown)
if AudioHardwareCreateAggregateDevice(device as CFDictionary, &aggregate) != noErr {
    AudioHardwareDestroyProcessTap(tapID)
    fail("建不了聚合声音设备")
}

var format = AudioStreamBasicDescription()
size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
addr.mSelector = kAudioTapPropertyFormat
AudioObjectGetPropertyData(tapID, &addr, 0, nil, &size, &format)
let channels = Int(format.mChannelsPerFrame)
let interleaved = format.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0
var timebase = mach_timebase_info_data_t()
mach_timebase_info(&timebase)
out.write("{\"rate\": \(Int(format.mSampleRate))}\n".data(using: .utf8)!)

func sample(_ v: Float) -> Int16 { Int16(max(-1, min(1, v)) * 32767) }

var procID: AudioDeviceIOProcID?
let queue = DispatchQueue(label: "audiotap")
let status = AudioDeviceCreateIOProcIDWithBlock(&procID, aggregate, queue) { _, input, inTime, _, _ in
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    guard let first = buffers.first, let base = first.mData else { return }
    let frames: Int = interleaved ? Int(first.mDataByteSize) / (4 * max(1, channels)) : Int(first.mDataByteSize) / 4
    if frames == 0 { return }
    var pcm = [Int16](repeating: 0, count: frames * 2)
    if interleaved {
        let f = base.assumingMemoryBound(to: Float.self)
        for i in 0..<frames {
            pcm[2 * i] = sample(f[i * channels])
            pcm[2 * i + 1] = sample(f[i * channels + (channels > 1 ? 1 : 0)])
        }
    } else {
        let left = base.assumingMemoryBound(to: Float.self)
        let right = (buffers.count > 1 ? buffers[1].mData : base)!.assumingMemoryBound(to: Float.self)
        for i in 0..<frames {
            pcm[2 * i] = sample(left[i])
            pcm[2 * i + 1] = sample(right[i])
        }
    }
    var at = Double(inTime.pointee.mHostTime) * Double(timebase.numer) / Double(timebase.denom) / 1e9
    var n = UInt32(frames).littleEndian
    var packet = Data(bytes: &at, count: 8)
    packet.append(Data(bytes: &n, count: 4))
    pcm.withUnsafeBytes { packet.append(contentsOf: $0) }
    if (try? out.write(contentsOf: packet)) == nil { exit(0) }  // 管道那头关了：不用再抓
}
if status != noErr || AudioDeviceStart(aggregate, procID) != noErr { fail("开不了声音设备") }

DispatchQueue.global().async {  // 跟着名单走；父进程走了、或那边停了（管道文件删掉了）：收拾好退出
    var described = global(kAudioTapPropertyDescription)
    while kill(parent, 0) == 0 && access(args[2], F_OK) == 0 {  // 没声音时一直不写，靠写失败发现不了那边停了
        usleep(muted ? 30_000 : 500_000)
        let now = matching(owners())
        if now == current { continue }
        current = now
        tap.processes = now
        var ref = tap
        AudioObjectSetPropertyData(tapID, &described, 0, nil, UInt32(MemoryLayout<CATapDescription>.size), &ref)
    }
    AudioDeviceStop(aggregate, procID)
    AudioDeviceDestroyIOProcID(aggregate, procID!)
    AudioHardwareDestroyAggregateDevice(aggregate)
    AudioHardwareDestroyProcessTap(tapID)
    exit(0)
}
dispatchMain()
