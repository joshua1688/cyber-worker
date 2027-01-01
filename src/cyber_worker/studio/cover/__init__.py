"""macOS 的辅助窗口程序（WKWebView 外壳），编到 user_data/bin 里，Swift 源码变了就重编；只在 macOS 上用。

- 全屏窗口（cover.swift）：盖满屏幕的无边框程序，里面是工作室的全屏页面。系统全屏（浏览器的全屏 API）会开一个
  单独的桌面空间，那时后台打开的程序读不到窗口，助手搬不动它；盖满屏幕的普通窗口没有这个问题。
- 直播场景窗口（scene.swift）：放在一块专用虚拟屏上的只读页面（同 OBS 的浏览器源），录像和推流抓这块屏。
- 后台网页（headless.swift）：macOS 外壳，看不见的网页里跑共用脚本（找视频 sniff.js、读标题 page_title.js），按行报回来。
- 按进程抓声音（audio_tap.swift）：录像、推流要带上某个程序的声音（投屏的手机）。录系统声音的权限只给带用途说明的
  应用，所以它是个 .app、由系统启动，声音写进命名管道。
- 黑屏（blackout.swift）：把所有屏幕调成全黑（伽马曲线清零，屏幕其实开着，录屏照常），有真实的鼠标、键盘输入就亮回来。
- 桌面应用（desktop.swift）：小窗口 + 菜单栏图标，开权限、启动和停掉工作室、每日小任务（docs/desktop.md）。装在
  ~/Applications，界面是各平台共用的 desktop/，用固定证书签名。
- 助手的浏览器（browser.swift）：助手打开网页用的独立浏览器（不碰用户的浏览器；记住登录，不留网页）。界面（标签条、地址栏）
  是各平台共用的 browser/chrome.html，外壳只管窗口和每个标签页的网页组件。
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.automation.media import headless
from cyber_worker.studio.cover import signing

HERE = Path(__file__).parent
PROJECT = HERE.parents[3]  # 仓库根目录
COMPILE_TIMEOUT = 180  # 第一次编译 Swift 要几十秒
HELPERS_ENV = "CW_HELPERS"  # 安装包里编好的辅助程序放在哪（desktop.swift 启动工作室时给）：有就直接用，不在用户电脑上编


@dataclass(frozen=True)
class Helper:
    source: Path
    app_name: str     # user_data/bin 下的 .app 名
    exe: str
    bundle: str
    title: str
    resources: tuple[Path, ...] = ()  # 一起放进 Contents/Resources 的文件（各平台共用的网页界面）
    audio_use: str = ""  # 要录系统声音：系统问权限时给用户看的用途（Info.plist NSAudioCaptureUsageDescription）
    extra: tuple[tuple[str, object], ...] = ()  # Info.plist 里另外要的几项
    signed: bool = False  # 用本机固定的证书签（signing.py）：重编以后系统还认得是同一个程序，开过的权限不掉
    icon: Path | None = None  # 程序图标（.icns，icons/ 下；画法见同名的 make_ 脚本）


COVER = Helper(HERE / "cover.swift", "赛博打工人全屏.app", "cover", "com.cyberworker.cover", "赛博打工人全屏",
               icon=HERE / "icons" / "cover.icns")
SCENE = Helper(HERE / "scene.swift", "赛博打工人直播画面.app", "scene", "com.cyberworker.scene", "赛博打工人直播画面",
               icon=HERE / "icons" / "scene.icns")
SHARED_SHIM = HERE.parent.parent / "automation" / "netcap" / "shared_worker_shim.js"
HEADLESS = Helper(HERE / "headless.swift", headless.APP, headless.EXE, "com.cyberworker.headless", "赛博打工人后台网页",
                  (SHARED_SHIM,), icon=HERE / "icons" / "headless.icns")
AUDIO_TAP = Helper(HERE / "audio_tap.swift", "赛博打工人录音.app", "audiotap", "com.cyberworker.audiotap", "赛博打工人录音",
                   audio_use="听聊天里的语音消息；录像和直播里带上手机投屏等程序自己的声音",
                   icon=HERE / "icons" / "audio_tap.icns", signed=True)
BLACKOUT = Helper(HERE / "blackout.swift", "赛博打工人黑屏.app", "blackout", "com.cyberworker.blackout", "赛博打工人黑屏",
                  icon=HERE / "icons" / "blackout.icns")
BROWSER = Helper(HERE / "browser.swift", "浏览器.app", "browser", "com.cyberworker.browser", "浏览器",
                 (HERE / "browser" / "chrome.html", HERE.parent.parent / "automation" / "media" / "sniff.js", SHARED_SHIM),
                 icon=HERE / "icons" / "browser.icns",
                 extra=(("CFBundleDevelopmentRegion", "zh-Hans"), ("CFBundleLocalizations", ["zh-Hans"])))  # 系统控件的字也是中文

UI = HERE / "desktop"
DESKTOP = Helper(HERE / "desktop.swift", "赛博打工人.app", "desktop", "com.cyberworker.desktop", "赛博打工人",
                 (UI / "app.html", UI / "app.css", UI / "app.js", HERE.parent / "static" / "logo.png"),
                 icon=HERE / "icons" / "desktop.icns", signed=True,
                 extra=(("LSUIElement", False), ("CFBundleShortVersionString", "1.0.0"),
                        ("NSLocalNetworkUsageDescription", "连接你家里或公司那台电脑上的模型服务，也让手机能连上来"),
                        ("NSAppleEventsUsageDescription", "替你打开、切换和排好别的程序的窗口"),
                        ("NSMicrophoneUsageDescription", "听你说话、听程序里的语音消息")))

_building = threading.Lock()


def app_path(user_data: Path, helper: Helper = COVER) -> Path:
    if helper is DESKTOP:  # 用户自己从系统里打开的：放在系统找得到的地方
        return Path.home() / "Applications" / helper.app_name
    return user_data / "bin" / helper.app_name


# 网页内容不走系统的 ATS 检查（浏览器都这么设）：不然抓包代理签的证书即使网页窗口自己信了，系统也照样拒
ATS = {"NSAllowsLocalNetworking": True, "NSAllowsArbitraryLoadsInWebContent": True}


def _source_hash(helper: Helper) -> str:
    """源码、要放进去的文件和 ATS 设定一起算：哪个变了都重编。"""
    h = hashlib.sha256(helper.source.read_bytes() + repr(sorted(ATS.items())).encode() + helper.audio_use.encode()
                       + repr((helper.extra, helper.signed)).encode())
    for f in (*helper.resources, *([helper.icon] if helper.icon else [])):
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def info_plist(helper: Helper) -> bytes:
    extra: dict = {"NSAudioCaptureUsageDescription": helper.audio_use} if helper.audio_use else {}
    if helper.icon:
        extra["CFBundleIconFile"] = helper.icon.stem
    return plistlib.dumps({**extra,
        "CFBundleDisplayName": helper.title, "CFBundleName": helper.title, "CFBundleExecutable": helper.exe,
        "CFBundleIdentifier": helper.bundle, "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
        "LSMinimumSystemVersion": "12.0", "NSHighResolutionCapable": True, "LSUIElement": True,
        "NSAppTransportSecurity": ATS,
        "CWSourceHash": _source_hash(helper), **dict(helper.extra), **_place(helper),
    })


def _place(helper: Helper) -> dict[str, str]:
    """桌面应用要自己启动工作室：从系统里打开的程序没有终端的 PATH，项目在哪、uv 在哪编的时候写进去。"""
    if helper is not DESKTOP:
        return {}
    return {"CWProject": str(PROJECT), "CWUv": shutil.which("uv") or str(Path.home() / ".local/bin/uv")}


def ready(user_data: Path, helper: Helper = COVER) -> bool:
    """编好了，而且是用现在的源码编的。"""
    app = app_path(user_data, helper)
    try:
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False
    return (app / "Contents/MacOS" / helper.exe).is_file() and info.get("CWSourceHash") == _source_hash(helper)


def install(user_data: Path, helper: Helper = COVER) -> bool:
    """缺了或过时了就编。编不了（不是 macOS、没有 swiftc）返回 False：全屏退回浏览器的做法，直播画面退回虚拟屏原画面。"""
    if sys.platform != "darwin":
        return False
    with _building:
        if ready(user_data, helper):
            return True
        dest = app_path(user_data, helper)
        if prebuilt := os.environ.get(HELPERS_ENV):
            return _copy_prebuilt(Path(prebuilt) / helper.app_name, dest)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                app = Path(tmp) / helper.app_name
                (app / "Contents/MacOS").mkdir(parents=True)
                subprocess.run(["swiftc", "-O", str(helper.source), "-o", str(app / "Contents/MacOS" / helper.exe)],
                               capture_output=True, timeout=COMPILE_TIMEOUT, check=True)
                (app / "Contents/Info.plist").write_bytes(info_plist(helper))
                files = (*helper.resources, *([helper.icon] if helper.icon else []))
                if files:
                    (app / "Contents/Resources").mkdir()
                    for f in files:
                        shutil.copyfile(f, app / "Contents/Resources" / f.name)
                subprocess.run(["codesign", "--force", *(signing.args(user_data) if helper.signed else ["--sign", "-"]),
                                str(app)], capture_output=True, timeout=60, check=True)
                if dest.exists():
                    shutil.rmtree(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(app), dest)
        except (OSError, subprocess.SubprocessError):
            return False
        return True


def _copy_prebuilt(source: Path, dest: Path) -> bool:
    if not source.is_dir():
        return False
    try:
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, dest, symlinks=True)
    except OSError:
        return False
    return True


def open_cover(user_data: Path, url: str, storage: dict[str, str]) -> bool:
    """打开全屏窗口。还没编好就在后台开始编，这次返回 False（页面先用浏览器全屏）。"""
    if sys.platform != "darwin":
        return False
    if not ready(user_data):
        threading.Thread(target=install, args=(user_data,), daemon=True).start()
        return False
    seed = _seed(user_data, storage, "cover")
    try:
        subprocess.Popen(["open", "-n", str(app_path(user_data)), "--args", url, str(seed)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        seed.unlink(missing_ok=True)
        return False
    return True


def cover_open(user_data: Path) -> bool:
    """全屏窗口还开着没有（用 open 打开的，工作室手里没有它的进程：按可执行文件的路径找）。"""
    if sys.platform != "darwin":
        return False
    return _running(user_data, COVER)


def _exe(user_data: Path, helper: Helper) -> Path:
    return app_path(user_data, helper) / "Contents/MacOS" / helper.exe


def _running(user_data: Path, helper: Helper) -> bool:
    try:
        return subprocess.run(["pgrep", "-f", str(_exe(user_data, helper))], capture_output=True,
                              timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def blackout_on(user_data: Path) -> bool:
    """黑屏（已经黑着就不再开一个）。还没编好：后台开始编，这次返回 False。"""
    if sys.platform != "darwin":
        return False
    if _running(user_data, BLACKOUT):
        return True
    if not ready(user_data, BLACKOUT):
        threading.Thread(target=install, args=(user_data, BLACKOUT), daemon=True).start()
        return False
    try:
        subprocess.run(["open", "-n", "-g", str(app_path(user_data, BLACKOUT))], capture_output=True, timeout=10,
                       check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def blackout_running(user_data: Path) -> bool:
    return sys.platform == "darwin" and _running(user_data, BLACKOUT)


def blackout_off(user_data: Path) -> bool:
    """亮回来：让黑屏程序自己恢复再退出（SIGTERM）。本来就没黑返回 False。"""
    if not blackout_running(user_data):
        return False
    try:
        subprocess.run(["pkill", "-TERM", "-f", str(_exe(user_data, BLACKOUT))], capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def install_all(user_data: Path) -> None:
    for helper in (COVER, SCENE, HEADLESS, BROWSER, AUDIO_TAP, BLACKOUT):
        install(user_data, helper)


def update_desktop(user_data: Path) -> None:
    """桌面应用装过、源码变了：换成新编的。正开着的接着用旧的，下次打开就是新的。
    没装过的不装（cyber-worker desktop 才装）；从安装包来的不管（换新版要重新装）。"""
    if HELPERS_ENV in os.environ:
        return
    if sys.platform == "darwin" and app_path(user_data, DESKTOP).exists():
        install(user_data, DESKTOP)


def _seed(user_data: Path, storage: dict[str, str], name: str) -> Path:
    seed = user_data / "tmp" / f"{name}-{uuid.uuid4().hex}.json"
    seed.parent.mkdir(parents=True, exist_ok=True)
    seed.write_text(json.dumps(storage, ensure_ascii=False), encoding="utf-8")
    return seed


def open_scene(user_data: Path, display_id: int, url: str, storage: dict[str, str]) -> subprocess.Popen | None:
    """在这块显示器（CGDirectDisplayID）上打开直播场景窗口；直接运行可执行文件（不经 open），父进程能结束它。
    还没编好返回 None（这次退回虚拟屏原画面，后台开始编）。"""
    if sys.platform != "darwin":
        return None
    if not ready(user_data, SCENE):
        threading.Thread(target=install, args=(user_data, SCENE), daemon=True).start()
        return None
    seed = _seed(user_data, storage, "scene")
    exe = app_path(user_data, SCENE) / "Contents/MacOS" / SCENE.exe
    try:
        return subprocess.Popen([str(exe), url, str(display_id), str(seed)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        seed.unlink(missing_ok=True)
        return None
