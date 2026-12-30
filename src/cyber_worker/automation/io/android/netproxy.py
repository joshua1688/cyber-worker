"""手机 / 平板的网络请求交给抓包：助手用着这台设备时，把它的系统代理临时指到电脑上的抓包（adb reverse，
走数据线，不用同一个 Wi-Fi），还回去时改回来。

能解开多少看设备信不信本机根证书：
- 有 root：根证书装成系统证书（放进系统证书目录：Android 14 起是 conscrypt 模块的 cacerts，之前是 /system/etc/security/cacerts）。
  只盖一层内存盘，不写系统分区，设备一重启就还原；每次接手时看还在不在，不在再装。
- 没有 root：证书放进设备的「下载」文件夹，打开安全设置，请用户自己装成普通证书（只问一次）。
  浏览器和信普通证书的应用能解开，别的应用握手失败一次就只放行（只记连过哪些网站、传了多少），不影响用。
不走系统代理的应用（自己连网的、HTTP/3）抓不到。

设备上的代理设置不会自己还原：拔线前没还回来就一直指着电脑（设备上不了网）。所以只在用着时开，
还回去、工作室退出时关；记下开过的设备（STATE），下次接上或工作室启动时先把没关掉的关掉。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.io.android import adb as adb_mod

HOST = "127.0.0.1"                     # 设备上看到的代理地址：adb reverse 把它接到电脑上同一个端口
REMOTE_CA = "/data/local/tmp/cw-capture-ca.pem"
REMOTE_SCRIPT = "/data/local/tmp/cw-capture-ca.sh"
USER_CA = "/sdcard/Download/cyber-worker-ca.crt"
SYSTEM_DIR = "/system/etc/security/cacerts"
APEX_DIR = "/apex/com.android.conscrypt/cacerts"
STAGE = "/data/local/tmp/cw-cacerts"
OFF = ":0"                              # settings 里「不用代理」的写法
ASK_KEY = "device-ca"
ASK_TEXT = ("要看{label}上应用的网络内容，得在设备上装一张证书。我已经把证书放进它的「下载」文件夹、打开了安全设置："
            "点「加密与凭据」→「安装证书」→「CA 证书」，选 cyber-worker-ca.crt。不装也能用，只是大多数内容看不到。")
ASK_OPTIONS = [{"title": "装好了", "detail": ""}, {"title": "先不装", "detail": "只记连过哪些网站"}]

# 有 root 时装系统证书：先把现有的证书连同我们的放到一个临时目录，在系统证书目录上盖一层内存盘再拷回去；
# Android 14 起证书在 conscrypt 模块里，要绑到每个进程看到的那个目录上（zygote 和已经开着的应用）
_SYSTEM_SCRIPT = r"""
set -e
SRC={system}
[ -d {apex} ] && SRC={apex}
rm -rf {stage}; mkdir -p {stage}
cp $SRC/* {stage}/
cp {pem} {stage}/{name}
if ! mount | grep -q " {system} "; then mount -t tmpfs tmpfs {system}; fi
cp {stage}/* {system}/
chown root:root {system}/*; chmod 644 {system}/*; chcon u:object_r:system_file:s0 {system}/* 2>/dev/null || true
if [ -d {apex} ]; then
  mount --bind {system} {apex}
  for z in $(pidof zygote zygote64); do
    nsenter --mount=/proc/$z/ns/mnt -- mount --bind {system} {apex} 2>/dev/null || true
    for p in $(ps -A -o PID,PPID | awk -v z=$z '$2==z {{print $1}}'); do
      nsenter --mount=/proc/$p/ns/mnt -- mount --bind {system} {apex} 2>/dev/null || true
    done
  done
fi
rm -rf {stage}
echo CW_OK
"""


def rooted(a: adb_mod.Adb) -> bool:
    try:
        return "uid=0" in a.shell("id", check=False) or "uid=0" in a.shell("su -c id", check=False, timeout=8)
    except adb_mod.AdbError:
        return False


def _as_root(a: adb_mod.Adb, script: str, local: Path) -> str:
    """脚本推到设备上再用 root 跑（不经命令行引号）。"""
    local.write_text(script, encoding="utf-8")
    a.push(local, REMOTE_SCRIPT)
    run = f"sh {REMOTE_SCRIPT}"
    out = a.shell(run if "uid=0" in a.shell("id", check=False) else f"su -c '{run}'", check=False, timeout=60)
    a.shell(f"rm -f {REMOTE_SCRIPT}", check=False)
    return out


def system_ca_present(a: adb_mod.Adb, name: str) -> bool:
    out = a.shell(f"ls {APEX_DIR}/{name} {SYSTEM_DIR}/{name} 2>/dev/null", check=False)
    return name in out


def install_system_ca(a: adb_mod.Adb, pem: Path, name: str) -> bool:
    """有 root：装成系统证书（只到下次重启）。装好或本来就有返回 True。"""
    if system_ca_present(a, name):
        return True
    a.push(pem, REMOTE_CA)
    script = _SYSTEM_SCRIPT.format(system=SYSTEM_DIR, apex=APEX_DIR, stage=STAGE, pem=REMOTE_CA, name=name)
    out = _as_root(a, script, pem.with_name("android-ca.sh"))
    return "CW_OK" in out and system_ca_present(a, name)


def offer_user_ca(a: adb_mod.Adb, pem: Path) -> None:
    """没有 root：证书放进「下载」，打开安全设置，剩下的请用户在设备上点。"""
    a.push(pem, USER_CA)
    a.shell("am start -a android.settings.SECURITY_SETTINGS", check=False)


def proxy_of(a: adb_mod.Adb) -> str:
    out = a.shell("settings get global http_proxy", check=False).strip()
    return "" if out in ("", "null", OFF) else out


def ours(value: str) -> bool:
    return value.startswith(HOST + ":")


def point(a: adb_mod.Adb, port: int) -> bool:
    """系统代理指到电脑上的抓包。用户自己设了别的代理就不动，返回 False。"""
    now = proxy_of(a)
    if now and not ours(now):
        return False
    a.run("reverse", f"tcp:{port}", f"tcp:{port}")
    a.shell(f"settings put global http_proxy {HOST}:{port}")
    return True


def clear(a: adb_mod.Adb) -> None:
    """改回不用代理（只改我们设的），去掉我们的端口转接。"""
    now = proxy_of(a)
    if ours(now):
        a.shell(f"settings put global http_proxy {OFF}", check=False)
        a.run("reverse", "--remove", f"tcp:{now.rsplit(':', 1)[1]}", check=False)


class DeviceNet:
    """一台台设备接进抓包。port：电脑上手机那一路代理的端口（0 = 抓包没开）；ca：根证书（PEM）和它的系统证书文件名；
    ask：顺口问用户一句（键、问题、选项、选了以后）；state：记开过哪些设备、问过谁装普通证书。"""

    def __init__(self, port: Callable[[], int], ca: Callable[[], tuple[Path, str] | None], state: Path,
                 ask: Callable[[str, str, list[dict], Callable[[int], str]], None] | None = None,
                 find_adb: Callable[[], Path | None] = adb_mod.find_adb):
        self.port, self.ca, self.state, self.ask, self.find_adb = port, ca, state, ask, find_adb
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _adb(self, serial: str) -> adb_mod.Adb | None:
        exe = self.find_adb()
        return adb_mod.Adb(exe, serial) if exe is not None else None

    def on(self, serial: str, label: str = "") -> str:
        """接手这台设备时调：装证书（能装的话）、指代理。返回一句说明（没做成的原因），做成了是空的。"""
        port, a = self.port(), self._adb(serial)
        if not port or a is None:
            return ""
        with self._lock:
            data = self._load()
            dev = data.setdefault(serial, {})
            ca = self.ca()
            if ca is not None:
                pem, name = ca
                if rooted(a):
                    dev["root"] = install_system_ca(a, pem, name)
                elif not dev.get("asked") and self.ask is not None:
                    offer_user_ca(a, pem)
                    dev["asked"] = True
                    self.ask(ASK_KEY, ASK_TEXT.format(label=label or "这台设备"), ASK_OPTIONS, lambda i: "好")
            try:
                pointed = point(a, port)
            except adb_mod.AdbError as e:
                return f"设备的网络没接进抓包：{e}"
            dev["on"] = pointed
            self._save(data)
        return "" if pointed else "设备上自己设了代理，没改它，这台的网络请求抓不到"

    def off(self, serial: str) -> None:
        a = self._adb(serial)
        if a is None:
            return
        with self._lock:
            data = self._load()
            try:
                clear(a)
            except adb_mod.AdbError:
                return  # 拔掉了：下次接上再关（leftovers）
            if serial in data:
                data[serial]["on"] = False
                self._save(data)

    def leftovers(self, serials: list[str]) -> None:
        """上次没关掉的（拔线、工作室没退干净）：接着的这几台里记着开过的都关掉。"""
        data = self._load()
        for s in serials:
            if data.get(s, {}).get("on"):
                self.off(s)

    def all_off(self) -> None:
        self.leftovers(list(self._load()))


current: DeviceNet | None = None  # 工作室接上抓包后设好；没设 = 设备不接抓包


def turn_on(serial: str, label: str = "") -> None:
    """接手设备时在后台调（adb 命令要一会儿，不拖慢接手）。"""
    net = current
    if net is not None and serial:
        threading.Thread(target=net.on, args=(serial, label), daemon=True, name="device-net").start()


def turn_off(serial: str) -> None:
    net = current
    if net is not None and serial:
        net.off(serial)
