"""打 macOS 安装包（.dmg，Apple 芯片）：Python、依赖、代码和编好的辅助程序都在应用里，用户电脑上什么都不用装。

    uv run python packaging/macos/build.py            # 放到 ~/cyber-worker-data/release/<版本>/

用固定的本机证书签名（studio/cover/signing.py），换新版后开过的权限还在；没有 Apple 开发者证书，不能公证，
第一次打开要用户到系统设置里点「仍要打开」。
"""
from __future__ import annotations

import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from cyber_worker.infra import fetch, models, resources  # noqa: E402
from cyber_worker.studio import cover  # noqa: E402
from cyber_worker.studio.cover import signing  # noqa: E402

MIN_MACOS = "14.2"  # torch、onnxruntime 要 14，按程序抓声音要 14.2
TARGET = f"arm64-apple-macos{MIN_MACOS}"
HELPERS = (cover.COVER, cover.SCENE, cover.HEADLESS, cover.BROWSER, cover.AUDIO_TAP, cover.BLACKOUT)
OUT = Path.home() / "cyber-worker-data" / "release"
WORK = Path.home() / "cyber-worker-data" / "macos-build"
# 不带：Claude 的官方程序（不能替它分发，用户装了就用装的）；只在开发时用的头文件、测试
DROP = ("claude_agent_sdk/_bundled", "torch/include", "torch/test", "PyObjCTest")


def run(*cmd: object, **kw) -> str:
    got = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if got.returncode:
        raise SystemExit(f"{' '.join(map(str, cmd))[:300]}\n{got.stdout[-2000:]}\n{got.stderr[-4000:]}")
    return got.stdout


def runtime(dest: Path) -> None:
    """一份独立的 Python，依赖按 uv.lock 装进去。"""
    shutil.copytree(sys.base_prefix, dest, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "EXTERNALLY-MANAGED"))
    python = dest / "bin/python3.11"
    wanted = WORK / "requirements.txt"
    run("uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes", "-o", wanted, cwd=ROOT)
    pip = ("uv", "pip", "install", "--quiet", "--python", python, "--break-system-packages", "--link-mode", "copy")
    run(*pip, "--no-deps", "-r", wanted)
    wheels = WORK / "wheel"
    shutil.rmtree(wheels, ignore_errors=True)
    run("uv", "build", "--wheel", "--quiet", "-o", wheels, ROOT)
    run(*pip, "--no-deps", next(wheels.glob("*.whl")))
    packages = dest / "lib/python3.11/site-packages"
    for name in DROP:
        shutil.rmtree(packages / name, ignore_errors=True)
    # 本机的路径不带出去：命令脚本（写死了打包时的位置，也用不上）、安装来源
    for f in (dest / "bin").iterdir():
        if not f.name.startswith("python"):
            f.unlink()
    for f in packages.glob("*.dist-info/direct_url.json"):
        f.unlink()
    for f in (dest / "lib/python3.11").glob("_sysconfigdata_*.py"):
        f.write_text(f.read_text(encoding="utf-8").replace(sys.base_prefix, "/install"), encoding="utf-8")
    library = dest / "lib/libpython3.11.dylib"
    run("install_name_tool", "-id", f"@rpath/{library.name}", library)
    run("codesign", "--force", "--sign", "-", library)
    # 先编好字节码：应用里不能再写文件。按内容认，不看修改时间；记的路径从 lib 开始
    subprocess.run([str(python), "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    "-s", str(dest), str(dest / "lib/python3.11")], capture_output=True)


def bundled(dest: Path) -> None:
    """装好就能用的资源，摆法和 user_data 一样：表情包（先跑 packaging/resources/build.py 打好）、挑图的模型。"""
    packs = ROOT / "packaging/resources/dist"
    entry = json.loads((packs / resources.INDEX).read_text(encoding="utf-8"))["stickers"]
    archive = packs / entry["file"]
    if hashlib.sha256(archive.read_bytes()).hexdigest() != entry["sha256"]:
        raise SystemExit("表情包的压缩包和清单对不上：重新跑 packaging/resources/build.py")
    fetch.unpack(archive, dest / "stickers")
    (dest / "stickers" / resources.PACK_MARK).write_text(
        json.dumps({"version": entry["version"], "sha256": entry["sha256"]}), encoding="utf-8")
    own = ROOT / "user_data/models"
    if not models.ready(own, "bge"):
        raise SystemExit("挑表情包的模型没下好：在 设置 › 功能组件 里下好「发表情包」")
    for f in models.MODELS["bge"].files:
        target = dest / "models/bge" / f.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(models.folder(own, "bge") / f.name, target)


def bundle(helper: cover.Helper, app: Path, extra: dict | None = None) -> None:
    (app / "Contents/MacOS").mkdir(parents=True)
    run("swiftc", "-O", "-target", TARGET, helper.source, "-o", app / "Contents/MacOS" / helper.exe)
    info = plistlib.loads(cover.info_plist(helper))
    for key in ("CWProject", "CWUv"):
        info.pop(key, None)
    info |= {"LSMinimumSystemVersion": MIN_MACOS} | (extra or {})
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    files = (*helper.resources, *([helper.icon] if helper.icon else []))
    (app / "Contents/Resources").mkdir(exist_ok=True)
    for f in files:
        shutil.copyfile(f, app / "Contents/Resources" / f.name)


def sign(app: Path, fixed: bool) -> None:
    run("codesign", "--force", *(signing.args(ROOT / "user_data") if fixed else ["--sign", "-"]), app)


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    stage, parts = WORK / "stage", WORK / "parts"
    for d in (stage, parts):
        shutil.rmtree(d, ignore_errors=True)
    # 各部分先在普通文件夹里做好再合起来：系统不让往已经成形的 .app 里写
    shell = parts / "shell"
    with ThreadPoolExecutor(3) as pool:
        tasks = [pool.submit(bundle, h, parts / "helpers" / h.exe) for h in HELPERS]
        tasks.append(pool.submit(bundle, cover.DESKTOP, shell, {
            "CWPackaged": True, "CFBundleShortVersionString": version, "CFBundleVersion": version}))
        tasks.append(pool.submit(runtime, parts / "runtime"))
        tasks.append(pool.submit(bundled, parts / "bundled"))
        for t in tasks:
            t.result()
    (parts / "runtime").rename(shell / "Contents/Resources/runtime")
    (parts / "bundled").rename(shell / "Contents/Resources/bundled")
    helpers = shell / "Contents/Resources/helpers"
    helpers.mkdir()
    for h in HELPERS:
        made = (parts / "helpers" / h.exe).rename(parts / "helpers" / h.app_name)
        sign(made, h.signed)
        made.rename(helpers / h.app_name)
    stage.mkdir()
    app = shell.rename(stage / cover.DESKTOP.app_name)
    sign(app, True)
    run("codesign", "--verify", "--strict", app)
    (stage / "Applications").symlink_to("/Applications")
    target = OUT / version / "cyber-worker.dmg"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    run("hdiutil", "create", "-volname", "赛博打工人", "-srcfolder", stage, "-format", "ULMO", "-ov", target)
    print(target, f"{target.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
