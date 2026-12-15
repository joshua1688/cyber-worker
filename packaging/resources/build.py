"""打资源包（不进代码仓库的大文件），可选上传到仓库发布页。

    uv run python packaging/resources/build.py                 # 只打包，放到 packaging/resources/dist/
    uv run python packaging/resources/build.py --upload        # 打包后上传（发布页标签 resources，标成 prerelease）

每个包一个 zip（里面一个顶层文件夹 = 包名），文件按名字排、时间固定，内容不变时 zip 一模一样、名字（带校验值）也不变，
不会重复上传。packs.json 在发布页原有的基础上更新，只打其中一个包也不会丢掉别的。
包名、解到哪里见 src/cyber_worker/infra/resources.py（PACKS）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from cyber_worker.infra import resources  # noqa: E402
from cyber_worker.infra.android import apps  # noqa: E402

DIST = Path(__file__).parent / "dist"
USER_DATA = ROOT / "user_data"
SKIP = {".made", resources.PACK_MARK, ".DS_Store"}  # 本机生成的缓存、记号：不打进包
STORED = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".apk", ".zip", ".mp4"}  # 本来就压缩过的：不再压
STAMP = (1980, 1, 1, 0, 0, 0)

# 每个包从哪儿来：一个文件夹（整个打进去）或几个文件
SOURCES = {
    "stickers": USER_DATA / "stickers",
    "android-store": apps.BUNDLED_STORE,
}


def files_of(src: Path) -> list[tuple[Path, str]]:
    if src.is_file():
        return [(src, src.name)]
    out = []
    for f in sorted(src.rglob("*")):
        rel = f.relative_to(src)
        if f.is_file() and not any(part in SKIP for part in rel.parts):
            out.append((f, rel.as_posix()))
    return out


def build(key: str, src: Path) -> dict:
    files = files_of(src)
    if not files:
        raise SystemExit(f"{key}：{src} 里没有文件")
    DIST.mkdir(parents=True, exist_ok=True)
    tmp = DIST / f"{key}.zip.tmp"
    with zipfile.ZipFile(tmp, "w") as z:
        for f, rel in files:
            info = zipfile.ZipInfo(f"{key}/{rel}", STAMP)
            info.compress_type = zipfile.ZIP_STORED if f.suffix.lower() in STORED else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(f, "rb") as src_f, z.open(info, "w") as out:
                while chunk := src_f.read(1 << 20):
                    out.write(chunk)
    sha = hashlib.sha256(tmp.read_bytes()).hexdigest()
    name = f"{key}-{sha[:12]}.zip"
    final = DIST / name
    tmp.replace(final)
    unpacked = sum(f.stat().st_size for f, _ in files)
    print(f"{key}: {len(files)} 个文件，{unpacked / 2**20:.0f} MB → {name}（{final.stat().st_size / 2**20:.0f} MB）")
    return {"version": date.today().isoformat(), "file": name, "size": final.stat().st_size, "sha256": sha,
            "unpacked": unpacked}


def current_index() -> dict:
    try:
        return resources._get_json(resources.BASE + resources.INDEX)
    except Exception:  # noqa: BLE001 —— 发布页上还没有：从空的开始
        return {}


def mark_local(key: str, entry: dict) -> None:
    """本机的源文件夹就是这个包：留记号，本机不会再去下一遍。"""
    src = SOURCES[key]
    if src.is_dir() and src == USER_DATA / resources.PACKS[key].dest:
        (src / resources.PACK_MARK).write_text(json.dumps({"version": entry["version"], "sha256": entry["sha256"]}),
                                              "utf-8")


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args, "-R", resources.REPO], capture_output=True, text=True, check=check)


def upload(paths: list[Path]) -> None:
    if gh("release", "view", resources.TAG, check=False).returncode != 0:
        gh("release", "create", resources.TAG, "--prerelease", "--latest=false", "--title", "资源包",
           "--notes", "程序用到时自动下载的资源包（表情包图片、应用宝安装包）。不是软件新版本。")
    gh("release", "upload", resources.TAG, *map(str, paths), "--clobber")
    print("已上传：", ", ".join(p.name for p in paths))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("packs", nargs="*", help="只打这几个包（默认全部）")
    ap.add_argument("--upload", action="store_true", help="打完上传到发布页")
    a = ap.parse_args()
    keys = a.packs or list(SOURCES)
    index = current_index()
    changed: list[Path] = []
    for key in keys:
        entry = build(key, SOURCES[key])
        old = index.get(key) or {}
        if old.get("sha256") == entry["sha256"]:
            entry["version"] = old.get("version", entry["version"])  # 内容没变：版本不变
            print(f"{key}: 和发布页上的一样，不用重传")
        else:
            changed.append(DIST / entry["file"])
        index[key] = entry
        mark_local(key, entry)
    (DIST / resources.INDEX).write_text(json.dumps(index, ensure_ascii=False, indent=1), "utf-8")
    if a.upload:
        if changed:
            upload([*changed, DIST / resources.INDEX])
        else:
            print("都没变，不用上传")


if __name__ == "__main__":
    main()
