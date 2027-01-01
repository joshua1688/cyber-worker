"""find_app / install_app：在应用市场里找安装包；下载、核对、装到接着的手机 / 平板上（sideload）。

能不能装由 engine/app_install 判断：包名、签名对不上一定不装，没东西可对的先问用户。安装包放在临时文件夹，装完就删。
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.io.android import apk, device
from cyber_worker.automation.io.android.adb import ASK_WHICH, Adb, AdbError, SeveralDevices, find_adb, one_device
from cyber_worker.engine import app_install, fuzzy, planner
from cyber_worker.engine.app_install import ASK, REFUSE, Listing
from cyber_worker.engine.planner.tools.install import UNVERIFIED
from cyber_worker.engine.units import file_size

SIZE_MAX = 3_000_000_000
NEXT = "用 device 的 open_app 打开看一眼能不能用，再告诉用户装好了"


class InstallTools:
    """LiveRunner 的一部分（mixin）。"""
    app_market: Any = None  # infra/web/app_market.AppMarket：工作室给
    _begin: Any
    _check: Any
    _touch: Any

    def _find_app(self, run, d) -> str:
        name = str(d.args["name"]).strip()
        step = self._begin(run, f"找「{name}」的安装包", d.think)
        try:
            rows = self.app_market.search(name) if self.app_market is not None else []
        except RuntimeError as e:
            step.failed = True
            return f"find_app 失败：应用市场{e}"
        step.hit = bool(rows)
        if not rows:
            return f"应用市场里没找到「{name}」：换全名再找一次，或者去它的官网看"
        lines = "\n".join(f"- {x.line()}，下载地址 {x.url}" for x in rows)
        return (f"应用市场里找「{name}」找到这些（名字像的不一定是它，看开发公司认）：\n{planner.as_data(lines)}")

    def _install_app(self, run, d) -> str:
        a = d.args
        app, package = str(a["app"]).strip(), str(a["package"]).strip()
        step = self._begin(run, f"装「{app}」", d.think)
        try:
            exe = find_adb()
            serial, label = one_device(str(a.get("device") or ""))
            assert exe is not None
            adb = Adb(exe, serial)
            with tempfile.TemporaryDirectory(prefix="cw-app-") as tmp:
                out = self._fetch_and_install(step, adb, app, package, a, Path(tmp))
            step.hit = True
            return f"「{app}」已经装到{label}上了（{out}）。{NEXT}"
        except SeveralDevices as e:
            step.failed = True
            return f"install_app 失败：{e}。{ASK_WHICH}，再带上 device 装一次"
        except _NotInstalled as e:
            step.failed, step.think = True, e.shown
            return str(e)
        except (AdbError, apk.BadApk, OSError) as e:
            step.failed, step.think = True, "没装上"
            return f"install_app 失败：{e}"
        finally:
            step.doing = ""
            self._touch()

    def _fetch_and_install(self, step, adb: Adb, app: str, package: str, a: dict, tmp: Path) -> str:
        url = str(a.get("url") or "")
        path = Path(str(a.get("path") or "")).expanduser()
        if url:
            path = self.app_market.download(url, tmp / "app.apk", lambda got: self._got(step, got), lambda: self._stopped())
        elif not path.is_file():
            raise apk.BadApk(f"本机没有这个文件：{path}")
        self._say_doing(step, "核对是不是原版")
        parts = apk.unbundle(path, tmp)
        infos = [apk.inspect(p) for p in parts]
        if len({(i.package, i.signer) for i in infos}) != 1:
            raise _NotInstalled("没装：这个安装包里几个文件的来路不一样，换一个来源的", "安装包有问题，没装")
        verdict, why = self._verify_package(infos[0], app, package, url)
        if verdict == REFUSE:
            raise _NotInstalled(f"没装：{why}。换一个来源的，不要再装这个文件", "安装包核对不上，没装")
        if verdict == ASK and not a.get("unverified_ok"):
            raise _NotInstalled(f"{UNVERIFIED}这个安装包是不是原版：{why}。{source_of(url, path)}。用户已经说过照装的，"
                                "现在就带 unverified_ok: true 再装一次，不用再问；没说过的，用 ask_user 把这一点和文件来自哪里"
                                "照实告诉他，问他照装还是算了", "核对不出是不是原版")
        self._say_doing(step, "正在装，手机上弹出来的请点允许")
        try:
            adb.install(*parts)
        except AdbError as e:
            raise _NotInstalled(f"没装上：{app_install.explain(str(e))}", "手机没装上") from e
        device.forget_apps(adb.serial)
        if not adb.has_package(package):
            raise _NotInstalled("手机说装好了，名单里却没有它：看一眼手机", "没装上")
        shown = next((x.name for x in device.list_apps(adb) if x.package == package), "")
        a_, b_ = fuzzy.normalize(app), fuzzy.normalize(shown)
        note = f"，手机上显示的名字是「{shown}」" if shown and a_ not in b_ and b_ not in a_ else ""
        return f"版本 {infos[0].version}，{why if verdict != ASK else '用户说照装'}{note}"

    def _verify_package(self, got, app: str, package: str, url: str) -> tuple[str, str]:
        mine = bool(url) and self.app_market.owns(url)
        listed: Listing | None = None
        signer = ""
        if package not in app_install.SIGNERS and got.package == package and self.app_market is not None:
            try:
                listed = app_install.best(self.app_market.search(app), package)
            except RuntimeError:
                listed = None
            if listed is not None and not mine:
                signer = self.app_market.signer(listed.url, apk.signer)
        return app_install.judge(got, package, listed, signer, from_market=mine)

    def _say_doing(self, step, text: str) -> None:
        self._check()
        step.doing = text
        self._touch()

    def _got(self, step, got: int) -> None:
        if got > SIZE_MAX:
            raise OSError("这个文件太大，不像是安装包")
        text = f"下载了 {file_size(got)}"
        if text != step.doing:
            self._say_doing(step, text)

    def _stopped(self) -> bool:
        self._check()  # 叫停了直接往外抛
        return False


def source_of(url: str, path: Path) -> str:
    """文件是从哪来的：由程序写，不让模型凭印象说成别的商店。"""
    if host := urlsplit(url).hostname:
        return f"文件是从 {host} 下的"
    return f"文件是电脑上的 {path.name}，说它从哪下的要照实际下载的网站写，记不清就说不确定"


class _NotInstalled(RuntimeError):
    """没装：消息给模型，shown 给用户看。"""

    def __init__(self, message: str, shown: str) -> None:
        super().__init__(message)
        self.shown = shown


@tool("find_app")
def _do_find_app(rt, c: Turn) -> None:
    c.done.append(rt._find_app(c.run, c.d))
    c.acted = True


@tool("install_app")
def _do_install_app(rt, c: Turn) -> None:
    c.done.append(rt._install_app(c.run, c.d))
    c.acted = True
