"""能接的智能体，和从 ACP Registry（官方登记处）装它们。

登记处给两种装法：现成的程序包（带校验值）、npm 包（用自带的 Node.js，装到数据文件夹里）。都不装进系统。
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.infra import fetch
from cyber_worker.infra.mcp import node

REGISTRY = "https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json"
TIMEOUT = 30
NPM_WAIT = 900


@dataclass(frozen=True)
class Entry:
    key: str
    registry: str        # 登记处里的编号
    title: str
    icon: str            # static/providers 里的图标
    careful: str = ""    # 动手前会先请示的那个模式：删东西要先问，得让它来请示


CATALOG = (
    Entry("claude", "claude-acp", "Claude Code", "claude", careful="default"),
    Entry("codex", "codex-acp", "Codex", "openai", careful="read-only"),
    Entry("gemini", "gemini", "Gemini CLI", "gemini", careful="default"),
    Entry("kimi", "kimi-code", "Kimi Code", "kimi", careful="default"),
    Entry("qwen", "qwen-code", "Qwen Code", "qwen", careful="default"),
)


def find(key: str) -> Entry | None:
    return next((e for e in CATALOG if e.key == key), None)


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=fetch.UA), timeout=TIMEOUT) as r:
        return r.read()


def platform_key() -> str:
    arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    return f"{'windows' if sys.platform == 'win32' else 'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}"


def install(entry: Entry, home: Path, node_root: Path, get: Callable[[str], bytes] = _get,
            run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> dict:
    """装到 home，回怎么启动：{cmd, env, version}。出错抛 OSError / LookupError / ValueError。"""
    listed = json.loads(get(REGISTRY)).get("agents") or []
    item = next((a for a in listed if a.get("id") == entry.registry), None)
    if item is None:
        raise LookupError(f"官方登记处里没有 {entry.title}")
    how, version = item.get("distribution") or {}, str(item.get("version") or "")
    if (pack := (how.get("binary") or {}).get(platform_key())) and pack.get("sha256"):
        return {**_binary(pack, home), "version": version}
    if pack := how.get("npx"):
        return {**_npm(pack, home, node_root, run), "version": version}
    raise LookupError(f"{entry.title} 没有这台电脑能用的版本")


def _binary(pack: dict, home: Path) -> dict:
    url = str(pack["archive"])
    archive = home.parent / "downloads" / f"{home.name}-{url.rsplit('/', 1)[-1]}"
    try:
        fetch.download(url, archive, sha256=str(pack["sha256"]))
        fetch.unpack(archive, home)
    finally:
        archive.unlink(missing_ok=True)
    program = (home / str(pack["cmd"])).resolve()
    if not program.is_file():  # 解包时去掉了唯一的顶层文件夹
        program = (home / Path(str(pack["cmd"])).name).resolve()
    if not program.is_file() or not program.is_relative_to(home.resolve()):
        raise OSError("装好了却找不到启动程序")
    return {"cmd": [str(program), *map(str, pack.get("args") or [])], "env": dict(pack.get("env") or {})}


def _npm(pack: dict, home: Path, node_root: Path, run) -> dict:
    package = str(pack["package"])
    bin_dir = node.ensure(node_root)
    program = shutil.which("npm", path=str(bin_dir)) or "npm"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}
    got = run([program, "install", "--prefix", str(home.resolve()), "--no-audit", "--no-fund", "--loglevel=error", package],
              capture_output=True, text=True, env=env, timeout=NPM_WAIT, cwd=home)
    if got.returncode != 0:
        raise OSError((got.stderr or "").strip()[-200:] or "安装失败")
    name = package.rsplit("@", 1)[0] if package.rfind("@") > 0 else package
    folder = home.resolve() / "node_modules" / name
    bins = json.loads((folder / "package.json").read_text(encoding="utf-8")).get("bin")
    script = bins if isinstance(bins, str) else (bins or {}).get(name.rsplit("/", 1)[-1]) or next(iter((bins or {}).values()), "")
    if not script or not (folder / script).is_file():
        raise OSError("装好了却找不到启动程序")
    exe = bin_dir / ("node.exe" if sys.platform == "win32" else "node")
    return {"cmd": [str(exe), str(folder / script), *map(str, pack.get("args") or [])], "env": dict(pack.get("env") or {})}
