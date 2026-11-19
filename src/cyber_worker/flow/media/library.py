"""视频库的文件夹结构（media library layout）：每个视频一个文件夹，文件夹名是视频名，里面的东西用固定的英文名。

    videos/
      周末徒步路线 Vlog/
        周末徒步路线 Vlog.mp4    视频（保留视频名，拖出去用也认得出）
        cover.jpg               封面
        info.json               链接、标题、时长、分辨率……（视频页靠它列出来）
        shots/shot01.jpg …      视频分析：每个分镜一张
        grid.jpg / grid-2.jpg … 视频分析：网格图
        transcript.md           视频分析：文字稿
        brief.json              视频分析：结果（分镜、时间、说的话）

migrate() 把以前平铺的（名字.mp4 / 名字.json / 名字.jpg / 名字-分镜/）搬成上面的样子，工作室启动时跑一次。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

MEDIA_EXT = (".mp4", ".m4v", ".webm", ".mov", ".mkv", ".flv")
COVER, INFO, TRANSCRIPT, BRIEF, SHOTS = "cover.jpg", "info.json", "transcript.md", "brief.json", "shots"
GRID = "grid"  # grid.jpg；多张是 grid-1.jpg、grid-2.jpg……
VECTORS = "vectors.npz"  # 每个镜头的画面向量（按文字找图、按图找图用）：shots = 镜头号，vectors = 向量
SUMMARY = "summary.json"  # 视频分析写的总结：{overall, parts: [{from, to, text, start, end}]}
FOUND = "found.json"  # 找全过的结果：{找什么: [{shot, start, end, what, said, score}]}，接着问同一个直接用
OLD_BRIEF = "-分镜"  # 以前的「名字-分镜/」
JUNK = (".DS_Store", "Thumbs.db", "desktop.ini")  # 系统自己放的小文件
# 链接 / 文件里的通用名字（播放列表、播放器的文件名）：不是视频的名字
GENERIC_NAMES = {"index", "playlist", "master", "main", "manifest", "chunklist", "prog_index", "video", "videos", "media",
                 "hls", "dash", "stream", "streams", "play", "player", "output", "file", "download", "source", "default", "mp4"}
_FALLBACK = re.compile(r"^\S+ \d{4}-\d{2}-\d{2} \d{2}\.\d{2}(?:-\d+)?$")  # 起不出名字时的「网站名 下载时间」


def grid_name(i: int, count: int) -> str:
    return f"{GRID}-{i}.jpg" if count > 1 else f"{GRID}.jpg"


def shot_name(index: int, width: int) -> str:
    return f"shot{index:0{width}d}.jpg"


def folder_for(root: Path, stem: str) -> Path:
    """新视频的文件夹：同名的已经有一个下好的视频就加 -2、-3；只有没下完的 .part 的接着用，好断点续下。"""
    path, n = root / stem, 2
    while (path / INFO).exists() or video_in(path) is not None:
        path, n = root / f"{stem}-{n}", n + 1
    return path


def rename(root: Path, video: Path, stem: str, title: str) -> Path:
    """改视频名：文件夹、视频文件一起改（同名的已经有了就加 -2），info.json 的标题、brief.json 里记的路径跟着改。
    返回新的视频路径。"""
    old = video.parent
    folder = old if stem == old.name else folder_for(root, stem)
    if folder != old:
        old.rename(folder)
    new = folder / f"{folder.name}{video.suffix}"
    if new.name != video.name:
        (folder / video.name).rename(new)
    info = folder / INFO
    try:
        meta = json.loads(info.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    meta["title"] = title
    info.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    if folder != old and (folder / BRIEF).exists():
        _repath(folder / BRIEF, {str(old / video.name): str(new), str(old): str(folder)})
    return new


def _repath(file: Path, swaps: dict[str, str]) -> None:
    """json 文件里记的路径换成新的（整个等于、或以旧文件夹开头的字符串）。"""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return

    def moved(x):
        if isinstance(x, str):
            if x in swaps:
                return swaps[x]
            for a, b in swaps.items():
                if x.startswith((a + "/", a + "\\")):
                    return b + x[len(a):]
            return x
        if isinstance(x, list):
            return [moved(v) for v in x]
        if isinstance(x, dict):
            return {k: moved(v) for k, v in x.items()}
        return x
    file.write_text(json.dumps(moved(data), ensure_ascii=False, indent=1), encoding="utf-8")


def video_in(folder: Path) -> Path | None:
    """文件夹里的视频文件（没下完的 .part 不算）。"""
    if not folder.is_dir():
        return None
    return next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in MEDIA_EXT and p.is_file()), None)


def videos(root: Path) -> list[Path]:
    """视频库里下好的视频（有 info.json 的），新的在前。"""
    if not root.is_dir():
        return []
    out = [v for d in root.iterdir() if d.is_dir() and (d / INFO).exists() and (v := video_in(d)) is not None]
    return sorted(out, key=lambda v: (v.parent / INFO).stat().st_mtime, reverse=True)


def info_of(video: Path) -> Path:
    return video.parent / INFO


def cover_of(video: Path) -> Path:
    return video.parent / COVER


def in_library(root: Path, video: Path) -> bool:
    """这个视频是视频库里的（videos/名字/名字.mp4），不是别处的。"""
    try:
        return video.resolve().parent.parent == root.resolve()
    except OSError:
        return False


def brief_dir(root: Path, video: Path) -> Path:
    """视频分析的结果放哪：视频库里的就放在它自己的文件夹；别处的视频在视频库里建一个同名文件夹放结果（视频不动）。"""
    if in_library(root, video):
        return video.parent
    return root / video.stem if not (root / video.stem / INFO).exists() else folder_for(root, video.stem)


def clear_brief(folder: Path) -> None:
    """重新分析前把上次的结果清掉（视频、封面、信息不动）。"""
    shutil.rmtree(folder / SHOTS, ignore_errors=True)
    for p in [*folder.glob(f"{GRID}.jpg"), *folder.glob(f"{GRID}-*.jpg"), folder / TRANSCRIPT, folder / BRIEF, folder / VECTORS,
              folder / SUMMARY, folder / FOUND]:
        p.unlink(missing_ok=True)


def load_json(folder: Path, name: str) -> dict | None:
    """视频文件夹里存的派生结果（总结、找过的结果）；没有或坏了就是 None。"""
    try:
        got = json.loads((folder / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


def save_json(folder: Path, name: str, data: dict) -> None:
    """先写临时文件再换上：写到一半退出也不会留下坏文件。"""
    tmp = folder / f".{name}"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(folder / name)


def load_vectors(folder: Path, numbers: list[int]):
    """存好的镜头画面向量 {镜头号: 向量}；没存、坏了、镜头对不上（重新分析过）就是 None。"""
    import numpy as np
    try:
        with np.load(folder / VECTORS) as z:
            shots, vecs = [int(n) for n in z["shots"]], z["vectors"]
    except (OSError, KeyError, ValueError):
        return None
    if sorted(shots) != sorted(numbers):
        return None
    return dict(zip(shots, vecs, strict=True))


def save_vectors(folder: Path, vectors: dict) -> None:
    import numpy as np
    shots = sorted(vectors)
    tmp = folder / f".{VECTORS}"
    with open(tmp, "wb") as f:
        np.savez(f, shots=np.array(shots, np.int32), vectors=np.stack([vectors[n] for n in shots]).astype(np.float32))
    tmp.replace(folder / VECTORS)


def auto_named(title: str) -> bool:
    """这个名字是程序自己起的（网站名 + 下载时间、通用文件名），不是视频的真标题：看懂内容以后值得提议改名。"""
    stem = re.sub(r"-\d+$", "", title.strip())
    return (bool(_FALLBACK.match(title.strip())) or stem.lower() in GENERIC_NAMES
            or bool(re.fullmatch(r"player(?:-\d+)?", stem, re.I)))


def words_of(folder: Path) -> str:
    """一个分析过的视频里能拿来认它的字：名字、标题、总结、文字稿。"""
    parts = [folder.name, str((load_json(folder, INFO) or {}).get("title") or "")]
    summary = load_json(folder, SUMMARY) or {}
    parts += [str(summary.get("overall") or ""), *(str(x.get("text") or "") for x in summary.get("parts") or [])]
    try:
        parts.append((folder / TRANSCRIPT).read_text(encoding="utf-8")[:200_000])
    except OSError:  # 没有文字稿文件：用分析结果里每个镜头说的话
        parts += [str(r.get("text") or "") for r in (load_json(folder, BRIEF) or {}).get("shots") or []]
    return "\n".join(parts)


def by_content(root: Path, words: str) -> list[Path]:
    """名字对不上时按内容找：名字、总结、文字稿里提到这几个字的分析过的视频（用户叫的是内容，名字常是网站起的）。"""
    want = words.strip()
    if not want:
        return []
    return [b.parent for b in sorted(root.glob(f"*/{BRIEF}"), key=lambda f: f.stat().st_mtime, reverse=True)
            if want in words_of(b.parent)]


def about(folder: Path, limit: int = 50) -> str:
    """一句话说这个视频讲什么（有总结用总结），给模型认视频用。"""
    overall = str((load_json(folder, SUMMARY) or {}).get("overall") or "").strip()
    return overall[:limit] + ("…" if len(overall) > limit else "")


def speech_poor(brief: dict) -> bool:
    """文字稿识别得很差：说的话大多是同一个词反复出现（「The.The.The.」，多半是音乐或没认出来的语言）。"""
    tokens = re.findall(r"\w+", " ".join(str(r.get("text") or "") for r in brief.get("shots") or []))
    if len(tokens) < 6:
        return False
    top = max(tokens.count(t) for t in set(tokens))
    return top / len(tokens) >= 0.5


def to_trash() -> bool:
    """删东西是挪进废纸篓（找得回来），还是直接删掉。"""
    return sys.platform == "darwin" and (Path.home() / ".Trash").is_dir()


def trash(path: Path) -> None:
    """删掉：Mac 上挪进废纸篓（删错了还能捡回来），别处直接删。"""
    bin_ = Path.home() / ".Trash"
    if to_trash():
        target, n = bin_ / path.name, 2
        while target.exists():
            target, n = bin_ / f"{path.name} {n}", n + 1
        try:
            shutil.move(str(path), str(target))
            return
        except OSError:
            pass
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


# ---------- 以前的平铺结构 → 每个视频一个文件夹 ----------
_OLD_SHOT = re.compile(r"镜头(\d+)\.jpg$")
_OLD_GRID = re.compile(r"网格图(?:-(\d+))?\.jpg$")


def _move_brief(old: Path, folder: Path) -> None:
    """「名字-分镜/」里的东西搬进视频文件夹，换成英文名；brief.json 里记的路径跟着改。"""
    renamed: dict[str, str] = {}
    shots = old / "分镜"
    if shots.is_dir():
        (folder / SHOTS).mkdir(exist_ok=True)
        for p in shots.iterdir():
            m = _OLD_SHOT.search(p.name)
            new = folder / SHOTS / (f"shot{m[1]}.jpg" if m else p.name)
            shutil.move(str(p), str(new))
            renamed[str(p)] = str(new)
    for p in old.glob("网格图*.jpg"):
        m = _OLD_GRID.search(p.name)
        new = folder / (grid_name(int(m[1]), 2) if m and m[1] else f"{GRID}.jpg")
        shutil.move(str(p), str(new))
        renamed[str(p)] = str(new)
    if (old / "文字稿.md").exists():
        shutil.move(str(old / "文字稿.md"), str(folder / TRANSCRIPT))
        renamed[str(old / "文字稿.md")] = str(folder / TRANSCRIPT)
    if (old / BRIEF).exists():
        try:
            brief = json.loads((old / BRIEF).read_text(encoding="utf-8"))
            for row in brief.get("shots") or []:
                row["image"] = renamed.get(row.get("image") or "", row.get("image") or "")
            brief["grids"] = [renamed.get(g, g) for g in brief.get("grids") or []]
            brief["transcript"] = renamed.get(brief.get("transcript") or "", brief.get("transcript") or "")
            (folder / BRIEF).write_text(json.dumps(brief, ensure_ascii=False, indent=1), encoding="utf-8")
            (old / BRIEF).unlink()
        except (OSError, ValueError):
            shutil.move(str(old / BRIEF), str(folder / BRIEF))
    if all(p.is_dir() or p.name in JUNK for p in old.rglob("*")):  # 只剩空文件夹和系统的小文件：删掉
        shutil.rmtree(old, ignore_errors=True)


def migrate(root: Path) -> int:
    """把以前平铺的视频搬进各自的文件夹。返回搬了几个。搬不动的（文件被占用）留在原地，下次再搬。"""
    if not root.is_dir():
        return 0
    moved = 0
    for video in sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in MEDIA_EXT):
        stem = video.stem
        try:
            folder = folder_for(root, stem)
            folder.mkdir(exist_ok=True)
            shutil.move(str(video), str(folder / video.name))
            for src, name in ((root / f"{stem}.json", INFO), (root / f"{stem}.jpg", COVER)):
                if src.exists():
                    shutil.move(str(src), str(folder / name))
            for part in (root / f"{video.name}.part", root / f"{video.name}.part.json"):
                if part.exists():
                    shutil.move(str(part), str(folder / part.name))
            pattern = re.compile(re.escape(stem + OLD_BRIEF) + r"(?:-\d+)?")
            olds = sorted((d for d in root.iterdir() if d.is_dir() and pattern.fullmatch(d.name)),
                          key=lambda d: d.stat().st_mtime)
            if olds:  # 分析过几次的：用最新那次，旧的挪进废纸篓
                _move_brief(olds[-1], folder)
                for d in olds[:-1]:
                    trash(d)
            moved += 1
        except OSError:
            continue
    for part in sorted(p for p in root.iterdir() if p.is_file() and p.name.endswith(".part")):  # 没下完的
        name = part.name[: -len(".part")]
        folder = root / Path(name).stem
        try:
            folder.mkdir(exist_ok=True)
            shutil.move(str(part), str(folder / part.name))
            if (root / f"{part.name}.json").exists():
                shutil.move(str(root / f"{part.name}.json"), str(folder / f"{part.name}.json"))
        except OSError:
            continue
    return moved
