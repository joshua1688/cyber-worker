"""版本更新：看 GitHub Releases 上最新的发布（GitHub REST API `releases/latest`），比现在新就提醒。

说明取发布说明里的列表行；安装包按系统挑附件（macOS .dmg / .zip，Windows .exe / .msi）。
更新 = 把安装包下到「下载」文件夹再打开它，装好重启就是新版本。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

REPO = "joshua1688/cyber-worker"
FEED_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
TIMEOUT = 10
NOTES_MAX = 6
EXTS = {"darwin": (".dmg", ".zip"), "win32": (".exe", ".msi", ".zip")}
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "cyber-worker-updater"}


class UpdateUnavailable(RuntimeError):
    """查不了或下不了，带一句给人看的话。"""


@dataclass
class Release:
    version: str
    notes: list[str]
    asset: str  # 这台电脑用的安装包下载地址；没有就空
    page: str  # 发布页

    def as_dict(self) -> dict:
        return asdict(self)


def newer(a: str, b: str) -> bool:
    """版本号 a 比 b 新（去掉开头的 v，按点分的数字比；认不出的部分当 0）。"""
    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(m.group()) if (m := re.match(r"\d+", p)) else 0 for p in v.lstrip("vV").split("."))
    return parts(a) > parts(b)


def notes_of(body: str) -> list[str]:
    """发布说明里的列表行（- / * / 1.），去掉 Markdown 记号；没有列表就取第一段。"""
    items = [re.sub(r"[*_`]", "", m.group(1)).strip() for m in re.finditer(r"^\s*(?:[-*]|\d+\.)\s+(.+)$", body, re.M)]
    if not items and body.strip():
        items = [re.sub(r"[#*_`]", "", body.strip().split("\n\n")[0]).strip()]
    return [i for i in items if i][:NOTES_MAX]


def asset_for(assets: list[dict], platform: str = sys.platform) -> str:
    exts = EXTS.get(platform, ())
    for ext in exts:
        for a in assets:
            if str(a.get("name", "")).lower().endswith(ext):
                return str(a.get("browser_download_url", ""))
    return ""


def latest(current: str, feed: str = FEED_URL, fetch=None) -> Release | None:
    """GitHub 上比 current 新的发布；已是最新 None。"""
    try:
        got = (fetch or _get_json)(feed)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # 一个发布都没有
            return None
        raise UpdateUnavailable("GitHub 暂时连不上，过会儿再试") from e
    except (OSError, ValueError) as e:
        raise UpdateUnavailable("GitHub 暂时连不上，过会儿再试") from e
    version = str(got.get("tag_name") or got.get("name") or "").lstrip("vV")
    if not version or not newer(version, current):
        return None
    return Release(version, notes_of(str(got.get("body") or "")), asset_for(got.get("assets") or []),
                   str(got.get("html_url") or f"https://github.com/{REPO}/releases"))


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.load(r)


def install(release: dict, downloads: Path, done) -> None:
    """后台把安装包下到 downloads 再打开它；做完调 done(一句话)。没有这台电脑能用的包就打开发布页。"""
    url = release.get("asset") or ""
    if not url:
        _open(release.get("page") or f"https://github.com/{REPO}/releases")
        done("没有这台电脑能直接装的包，打开了发布页")
        return

    def work() -> None:
        target = downloads / url.rsplit("/", 1)[-1]
        part = target.with_name(target.name + ".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r, open(part, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            part.replace(target)
        except OSError:
            part.unlink(missing_ok=True)
            done("新版本没下下来，过会儿再试")
            return
        _open(str(target))
        done(f"新版本下好了，装好后重启就是 {release.get('version')}")

    threading.Thread(target=work, name="update-install", daemon=True).start()


def _open(what: str) -> None:
    if sys.platform == "win32":
        os.startfile(what)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open", what])


def check_later(st, current: str, publish) -> None:
    """studio 启动后在后台查一次（设置里关了自动检查就不查）；查到了推给页面，查不到不出声。"""
    def work() -> None:
        try:
            found = latest(current)
        except UpdateUnavailable:
            return
        if found is not None:
            st.update = found.as_dict()
            publish(st)
    threading.Thread(target=work, name="update-check", daemon=True).start()
