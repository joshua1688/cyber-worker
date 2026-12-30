"""adb（Android Debug Bridge）：用 USB 接着的手机 / 平板：读是什么设备、往相册里放文件。

可以同时接好几台：每台按编号（serial）区分。
说的是哪台由 devices_named 认，分不出就先问。命令都有超时，出错抛 AdbError 并带上 adb 自己说的原因。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote

TIMEOUT = 60
BOOT_WAIT = 300          # 秒：冷启动最多等这么久
POLL = 2
STEADY = 3               # 安装服务连着答这么多次才算系统稳了（换语言后系统会自己软重启一次）
RESTARTING = ("Broken pipe", "Can't find service", "Failure calling service", "device offline")  # 系统正在重启时的断开


class AdbError(RuntimeError):
    pass


class Adb:
    def __init__(self, exe: Path, serial: str = ""):
        self.exe, self.serial = Path(exe), serial

    def run(self, *args: str, timeout: float = TIMEOUT, check: bool = True) -> str:
        cmd = [str(self.exe), *(["-s", self.serial] if self.serial else []), *args]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise AdbError(f"adb {' '.join(args[:2])} 超时了") from e
        out = (r.stdout or "") + (r.stderr or "")
        if check and r.returncode != 0:
            raise AdbError(out.strip() or f"adb {' '.join(args[:2])} 没成功")
        return out

    def shell(self, command: str, timeout: float = TIMEOUT, check: bool = True) -> str:
        return self.run("shell", command, timeout=timeout, check=check).replace("\r", "")

    def prop(self, name: str) -> str:
        return self.shell(f"getprop {name}", check=False).strip()

    def devices(self) -> list[str]:
        """连着的设备编号（状态是 device 的）。"""
        out = Adb(self.exe).run("devices", check=False)
        return [ln.split()[0] for ln in out.splitlines()[1:] if ln.strip().endswith("device")]

    def booted(self) -> bool:
        try:
            return self.prop("sys.boot_completed") == "1"
        except AdbError:
            return False

    def wait_boot(self, limit: float = BOOT_WAIT, stop=lambda: False) -> None:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if stop():
                raise AdbError("停下了")
            if self.booted():
                return
            time.sleep(POLL)
        raise AdbError("平板开机太久没好：关掉再试一次")

    def ready(self) -> bool:
        """开机完成、安装服务能答话。"""
        try:
            return self.booted() and "package:" in self.shell("pm path android", check=False, timeout=15)
        except AdbError:
            return False

    def wait_settled(self, limit: float = BOOT_WAIT, stop=lambda: False) -> None:
        """等系统稳下来：连着 STEADY 次都开好机、安装服务能答话。只看一次「开机完成」不够：
        开机时换语言，模拟器开完机还会把系统软重启一次，这时候装应用会断开。"""
        end, good = time.monotonic() + limit, 0
        while time.monotonic() < end:
            if stop():
                raise AdbError("停下了")
            good = good + 1 if self.ready() else 0
            if good >= STEADY:
                return
            time.sleep(POLL)
        raise AdbError("平板开机太久没好：关掉再试一次")

    def push(self, src: Path, dst: str) -> None:
        self.run("push", str(src), dst, timeout=TIMEOUT * 5)

    def install(self, *apks: Path) -> None:
        """装应用（分成几个包的一起给）；碰上系统正在重启（连接断开）就等它稳下来再装一次。"""
        for attempt in range(2):
            try:
                out = self.run("install-multiple" if len(apks) > 1 else "install", "-r", *map(str, apks), timeout=TIMEOUT * 10)
            except AdbError as e:
                out = str(e)
            if "Success" in out:
                return
            if attempt == 0 and any(m in out for m in RESTARTING):
                self.wait_settled()
                continue
            raise AdbError(out.strip() or "应用没装上")

    def has_package(self, name: str) -> bool:
        return f"package:{name}" in self.shell(f"pm list packages {name}", check=False).split()

    def packages(self) -> frozenset[str]:
        """装着、没停用的所有包名。"""
        out = self.shell("pm list packages -e", check=False)
        return frozenset(x.removeprefix("package:") for x in out.split() if x.startswith("package:"))

    def raw(self, *args: str, timeout: float = TIMEOUT) -> bytes:
        """exec-out：原样拿回二进制（截图），不经过 shell 换行转换。"""
        cmd = [str(self.exe), *(["-s", self.serial] if self.serial else []), "exec-out", *args]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise AdbError(f"adb {' '.join(args[:1])} 超时了") from e
        if r.returncode != 0:
            raise AdbError(r.stderr.decode(errors="replace").strip() or "adb 没成功")
        return r.stdout


# 设备卖的名字（「vivo Pad3 Pro」）：各家写在不同的属性里，按这个顺序找；都没有就用品牌 + 型号
MARKET_PROPS = ("ro.product.marketname", "ro.vivo.market.name", "ro.vendor.oplus.market.name",
                "ro.product.vendor.marketname", "ro.product.odm.marketname", "ro.config.marketing_name")


def device_name(adb: Adb) -> str:
    """从设备上真实读出来的名字，不写死：市场名 → 系统「设备名称」（关于手机里显示的，Android 7.1 起）→ 品牌 + 型号。"""
    for prop in MARKET_PROPS:
        if name := adb.prop(prop):
            return name
    if name := shown_name(adb):
        return name
    brand, model = adb.prop("ro.product.brand"), adb.prop("ro.product.model")
    if brand and model.casefold().startswith(brand.casefold()):  # 型号里已带品牌：不重复
        return model
    return " ".join(x for x in (brand, model) if x)


def shown_name(adb: Adb) -> str:
    """系统设置里的设备名称（Settings.Global.DEVICE_NAME）；没设是 null。"""
    try:
        name = adb.shell("settings get global device_name", check=False).strip()
    except AdbError:
        return ""
    return "" if name in ("", "null") else name


def find_adb() -> Path | None:
    """电脑上的 adb：PATH 里的，或者标准 SDK 位置里的。"""
    if found := shutil.which("adb"):
        return Path(found)
    homes = [os.environ.get("ANDROID_HOME", ""), os.environ.get("ANDROID_SDK_ROOT", ""),
             str(Path.home() / "Library/Android/sdk"), str(Path.home() / "Android/Sdk"),
             str(Path(os.environ.get("LOCALAPPDATA", "")) / "Android/Sdk")]
    for home in filter(None, homes):
        exe = Path(home) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
        if exe.exists():
            return exe
    return None


TABLET_DP = 600  # 最短边到这么多 dp 算平板（安卓自己分平板布局的界线）


def device_kind(adb: Adb) -> str:
    """手机还是平板：先看系统自己写的 ro.build.characteristics，没写就按屏幕最短边。读不出来说「移动设备」。"""
    if "tablet" in adb.prop("ro.build.characteristics").split(","):
        return "平板"
    size = re.search(r"(\d+)x(\d+)", adb.shell("wm size", check=False))
    dpi = re.search(r"(\d+)", adb.shell("wm density", check=False))
    if not size or not dpi or not int(dpi.group(1)):
        return "移动设备"
    short = min(int(size.group(1)), int(size.group(2))) * 160 / int(dpi.group(1))
    return "平板" if short >= TABLET_DP else "手机"


_SEEN_LOCK = threading.Lock()
_SEEN: dict[str, tuple[str, str]] = {}  # 设备编号 → (手机 / 平板, 名字)：连着时不会变；换一台编号不同，会重新读


def label_of(kind: str, name: str) -> str:
    """给人看的叫法：「平板（vivo Pad3 Pro）」「手机（…）」。"""
    return f"{kind}（{name}）" if name else kind


def connected_devices() -> list[tuple[str, str, str]]:
    """用 USB 接着的真设备（不算模拟器），按 adb 列出的顺序：[(编号, 手机 / 平板, 名字)]，都从设备上读。
    没接、没有 adb、读不到是空列表。"""
    exe = find_adb()
    if exe is None:
        return []
    with _SEEN_LOCK:  # 插拔检测线程和网页请求会同时来读：一次只让一个读、改缓存（同一台也不重复读）
        try:
            serials = [s for s in Adb(exe).devices() if not s.startswith("emulator-")]
            for gone in set(_SEEN) - set(serials):  # 拔掉了：下次接上（可能是别的设备）重新读
                del _SEEN[gone]
            for serial in serials:
                if serial not in _SEEN:
                    one = Adb(exe, serial)
                    _SEEN[serial] = (device_kind(one), device_name(one))
            return [(s, *_SEEN[s]) for s in serials]
        except (AdbError, OSError):
            return []


_CHOSEN = ""  # 接着好几台时用户选的那台（编号）；拔掉了就不算


def choose(serial: str) -> None:
    """用户选了用哪台：之后没说是哪台时都用它。"""
    global _CHOSEN
    _CHOSEN = serial


def chosen(found: list[tuple[str, str, str]] | None = None) -> str:
    """用户选的那台还接着就是它的编号，否则空的。"""
    found = connected_devices() if found is None else found
    return _CHOSEN if any(s == _CHOSEN for s, _, _ in found) else ""


def connected_device(serial: str = "") -> tuple[str, str]:
    """这台（没给编号：用户选的那台，没选就是接着的第一台）：(手机 / 平板, 名字)；没接、读不到是 ("", "")。"""
    found = connected_devices()
    serial = serial or chosen(found)
    for got, kind, name in found:
        if not serial or got == serial:
            return kind, name
    return "", ""


def device_label(serial: str = "") -> str:
    """这台的叫法（没给编号：用户选的那台，没选就是接着的第一台）；读不到就是空的。"""
    return label_of(*connected_device(serial))


def _publishing() -> tuple[str, str, str] | None:
    """发内容用哪台：用户选过的，没选过先用手机、再用平板。"""
    found = connected_devices()
    pick = chosen(found)
    order = sorted(found, key=lambda d: (d[0] != pick, d[1] != "手机"))
    return order[0] if order else None


def publishing_device() -> str:
    """发内容用的那台的叫法；没接是空的。"""
    got = _publishing()
    return label_of(*got[1:]) if got else ""


def publishing_packages() -> frozenset[str] | None:
    """那台上装了哪些包；没接、没读到是 None。"""
    exe, got = find_adb(), _publishing()
    if exe is None or got is None:
        return None
    try:
        return Adb(exe, got[0]).packages() or None
    except AdbError:
        return None


def device_labels() -> list[str]:
    """接着的每一台的叫法。"""
    return [label_of(kind, name) for _, kind, name in connected_devices()]


_LABELED = re.compile(r"(?:手机|平板|移动设备)[（(]([^（）()]+)[）)]")  # 点了名的叫法：「手机（Pixel 6）」


def missing_device(words: str) -> str:
    """点名的那台没接着：返回它的叫法；没点名、接着的就是空的。只说「手机」「平板」不算点名。"""
    said = _LABELED.search(words)
    if said is None:
        return ""
    name = said.group(1).strip().casefold()
    return "" if any(n and (n.casefold() in name or name in n.casefold()) for _, _, n in connected_devices()) else said.group(0)


def devices_named(words: str) -> list[tuple[str, str]]:
    """说的是哪台：[(编号, 叫法)]。说了设备名（「vivo Pad3 Pro」）就是那台；只说了「平板」「手机」按种类挑；
    还分不出来（「移动设备」）就用用户选过的那台，没选过就是全部。只接一台时就是那台；点了名的那台没接着是空的，不拿别的顶替。"""
    if missing_device(words):
        return []
    found = connected_devices()
    said = words.casefold()
    named = [d for d in found if d[2] and d[2].casefold() in said]
    if not named:
        named = [d for d in found if d[1] in ("平板", "手机") and d[1] in said] or found
    if len(named) > 1 and (pick := chosen(found)) and any(d[0] == pick for d in named):
        named = [d for d in named if d[0] == pick]
    return [(serial, label_of(kind, name)) for serial, kind, name in named]


def landscape(serial: str) -> bool:
    """设备现在是不是横着（屏幕转了 90 / 270 度）；读不到当竖着。"""
    exe = find_adb()
    if exe is None:
        return False
    try:
        out = Adb(exe, serial).shell("dumpsys display", check=False)
    except AdbError:
        return False
    found = re.search(r"mCurrentOrientation=(\d)", out)
    return found is not None and int(found.group(1)) % 2 == 1


class SeveralDevices(AdbError):
    """接着好几台、分不出说的是哪台：要先问用户。"""

    def __init__(self, labels: list[str]) -> None:
        self.labels = labels
        super().__init__(f"电脑上接着 {len(labels)} 台设备：{'、'.join(f'「{x}」' for x in labels)}，分不出要用哪台")


ASK_WHICH = "用 ask_user 问用户用哪台，选项就是这几台的叫法，用户选了再用那个叫法做"


def one_device(words: str = "") -> tuple[str, str]:
    """说的那一台：(编号, 叫法)。一台都没接抛 AdbError，分不出是哪台抛 SeveralDevices。"""
    hits = devices_named(words)
    if not hits and (gone := missing_device(words)) and (others := device_labels()):
        raise AdbError(f"电脑上没接着{gone}，现在接着的是{'、'.join(others)}：用 ask_user 问用户是把{gone}接上，"
                       "还是改用接着的这台，他选了再用那台的叫法做，不要自己换")
    if not hits:
        raise AdbError("电脑上没接手机或平板：请用户用数据线接上设备、在设备上打开 USB 调试并允许这台电脑")
    if len(hits) > 1:
        raise SeveralDevices([label for _, label in hits])
    return hits[0]


MEDIA_DIR = "/sdcard/DCIM/CyberWorker"  # 放进设备的视频、图片：相册里一个「CyberWorker」相簿


class DeviceMedia:
    """把电脑上的视频 / 图片放进 USB 接着的手机 / 平板相册（推到 DCIM 下再让媒体库扫一下）。只动文件，不碰应用。"""

    def label(self, device: str = "") -> str:
        """实际用的是哪台（叫法）；分不出、没接着是空的。"""
        hits = devices_named(device)
        return hits[0][1] if len(hits) == 1 else ""

    def put_media(self, path: Path, device: str = "") -> str:
        """device = 用户说的是哪台（叫法里的字）；接着好几台又分不出时抛 SeveralDevices。"""
        exe = find_adb()
        serial, _ = one_device(device)
        assert exe is not None
        adb = Adb(exe, serial)
        remote = f"{MEDIA_DIR}/{Path(path).name}"
        adb.shell(f"mkdir -p {MEDIA_DIR}")
        adb.run("push", str(path), remote, timeout=600)
        adb.shell("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "
                  + shlex.quote("file://" + quote(remote)), check=False)
        return remote
