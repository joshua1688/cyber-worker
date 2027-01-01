"""视频库的文件夹结构（media library layout）：每个视频一个文件夹，文件夹名是视频名，里面的东西用固定的英文名。

    videos/
      周末徒步路线 Vlog/
        周末徒步路线 Vlog.mp4    视频（保留视频名，拖出去用也认得出）
        cover.jpg               封面
        info.json               链接、标题、时长、分辨率、原网站上的作者和播放量……（视频页靠它列出来）
        watch.json              观看数据：看过几次、多久、看到哪（watch_stats.py）
        shots/shot01.jpg …      视频分析：每个分镜一张
        grid.jpg / grid-2.jpg … 视频分析：网格图
        transcript.md           视频分析：文字稿
        brief.json              视频分析：结果（分镜、时间、说的话）

migrate() 把以前平铺的（名字.mp4 / 名字.json / 名字.jpg / 名字-分镜/）搬成上面的样子，工作室启动时跑一次。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

from cyber_worker.engine import video_summary
from cyber_worker.engine.units import file_size

MEDIA_EXT = (".mp4", ".m4v", ".webm", ".mov", ".mkv", ".flv")
COVER, INFO, TRANSCRIPT, BRIEF, SHOTS = "cover.jpg", "info.json", "transcript.md", "brief.json", "shots"
SERIES = "series.json"  # 剧集文件夹（一次抓了好几个）：{title}；里面每集一个视频文件夹，结构和单个视频一样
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


TITLE_MAX = 60  # 文件夹 / 文件名最多几个字



def size_text(n: int | float) -> str:
    """文件大小给人看（engine/units.file_size）。"""
    return file_size(n)

def safe_name(title: str) -> str:
    """能当文件夹名、文件名的名字：系统不许的字符换成空格。"""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title or "").strip(" .")
    return re.sub(r"\s+", " ", name)[:TITLE_MAX] or "视频"


def grid_name(i: int, count: int) -> str:
    return f"{GRID}-{i}.jpg" if count > 1 else f"{GRID}.jpg"


def shot_name(index: int, width: int) -> str:
    return f"shot{index:0{width}d}.jpg"


EDITS = "edits"  # 剪好的视频：user_data/edits/<名字>/（<名字>.mp4、cover.jpg、edit.json、info.json），和下载的视频分开放


def edits_root(video_dir: Path) -> Path:
    """剪好的视频放哪：视频库旁边的 edits/。"""
    return Path(video_dir).parent / EDITS


def folder_for(root: Path, stem: str) -> Path:
    """新视频的文件夹：同名的已经有一个下好的视频就加 -2、-3；只有没下完的 .part 的接着用，好断点续下。"""
    path, n = root / stem, 2
    while (path / INFO).exists() or video_in(path) is not None:
        path, n = root / f"{stem}-{n}", n + 1
    return path


def rename(root: Path, video: Path, stem: str, title: str) -> Path:
    """改视频名：文件夹、视频文件一起改（同名的已经有了就加 -2），info.json 的标题、brief.json 里记的路径跟着改。
    返回新的视频路径。"""
    video = video.resolve()  # brief.json 里记的是绝对路径：相对路径对不上
    old = video.parent
    folder = old if stem == old.name else folder_for(old.parent, stem)  # 剧集里的就在剧集里改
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


def swap_paths(x, swaps: dict[str, str]):
    """一份数据里记的路径换成新的（整个等于、或以旧文件夹开头的字符串）；列表、字典原地改。"""
    if isinstance(x, str):
        if x in swaps:
            return swaps[x]
        return next((b + x[len(a):] for a, b in swaps.items() if x.startswith((a + "/", a + "\\"))), x)
    if isinstance(x, list):
        x[:] = [swap_paths(v, swaps) for v in x]
    elif isinstance(x, dict):
        for k, v in x.items():
            x[k] = swap_paths(v, swaps)
    return x


def moved_paths(root: Path, old: Path, new: Path) -> dict[str, str]:
    """视频从 old 挪到 new（都是视频文件的路径）：要换的写法，绝对路径和相对视频库的都有。"""
    root, out = root.resolve(), {}
    for a, b in ((old, new), (old.parent, new.parent)):
        out[str(a)] = str(b)
        out[a.relative_to(root).as_posix()] = b.relative_to(root).as_posix()
    return out


def _repath(file: Path, swaps: dict[str, str]) -> None:
    """json 文件里记的路径换成新的（整个等于、或以旧文件夹开头的字符串）。"""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    file.write_text(json.dumps(swap_paths(data, swaps), ensure_ascii=False, indent=1), encoding="utf-8")


RES_TIERS = (144, 240, 360, 480, 720, 1080, 1440, 2160, 4320)  # 清晰度档位（和视频页 common.js resLabel 一样）


def res_label(width: int | float, height: int | float) -> str:
    """几 p：按短边（竖屏视频也一样），宽屏太扁的按长边的 16:9 折算，取最近的标准档位。402×720 → 360p。"""
    w, h = float(width or 0), float(height or 0)
    line = max(min(w or h, h or w), max(w, h) * 9 / 16)
    if not line:
        return ""
    return f"{min(RES_TIERS, key=lambda t: abs(t - line))}p"


def video_in(folder: Path) -> Path | None:
    """文件夹里的视频文件（没下完的 .part 不算）。"""
    if not folder.is_dir():
        return None
    return next((p for p in sorted(folder.iterdir()) if p.suffix.lower() in MEDIA_EXT and p.is_file()), None)


def is_series(folder: Path) -> bool:
    return (folder / SERIES).is_file()


def folders(root: Path) -> list[Path]:
    """视频库里的视频文件夹：videos 下面一层的单个视频，加上剧集文件夹里的各集。"""
    if not root.is_dir():
        return []
    out: list[Path] = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        if is_series(d):
            out += [e for e in sorted(d.iterdir()) if e.is_dir() and not e.name.startswith(".")]
        else:
            out.append(d)
    return out


def briefs(root: Path) -> list[Path]:
    """做过视频分析的 brief.json（单个视频和剧集里的各集）。"""
    return [f / BRIEF for f in folders(root) if (f / BRIEF).is_file()]


def series_of(video: Path) -> Path | None:
    """这个视频所在的剧集文件夹；单个视频 = None。"""
    up = video.parent.parent
    return up if is_series(up) else None


def series_title(folder: Path) -> str:
    return str((load_json(folder, SERIES) or {}).get("title") or folder.name)


_RANGE = re.compile(r"\s*[（(]?(?:第\s*\d+\s*[-~～–—至到]\s*\d+\s*[集话話期]|全\s*\d+\s*[集话話期])[）)]?\s*$")


# 剧名前后的标签（影音库识别片名的通行做法）：开头方括号里的分类 / 来源（【华语短剧】[字幕组]），
# 末尾的连载状态（[完結]、（全集）、更新中）。中间的括号是名字的一部分，不动
_LEAD_TAG = re.compile(r"^\s*(?:【[^】]{1,30}】|\[[^\]]{1,30}\]|〖[^〗]{1,30}〗)\s*")
_STATUS_CJK = r"(?:已?完[結结]|全集|大[結结]局|更新中|[連连]載中|[連连]载中)"
_TAIL_TAG = re.compile(rf"\s*(?:[\[【（(〖]\s*(?:{_STATUS_CJK}|END|Fin)\s*[\]】）)〗]|[-–—·]?\s*{_STATUS_CJK})\s*$", re.I)


def series_name(title: str) -> str:
    """一部剧的名字：网页标题去掉开头的分类标签、末尾的「第1-4集」「全12集」和连载状态（[完結]、更新中）。
    去完是空的就用原来的。"""
    name = title.strip()
    for _ in range(4):  # 几个标签叠在一起（【分类】[字幕组]剧名 [完結] 第1-4集）：一层层去
        cut = _TAIL_TAG.sub("", _RANGE.sub("", _LEAD_TAG.sub("", name))).strip()
        if cut == name or not cut:
            break
        name = cut
    return name or title.strip()


def retitle_series(root: Path, series: Path, title: str) -> Path:
    """改一部剧的名字：剧集文件夹、series.json，和各集名字里带着的旧剧名（「旧剧名 第01集」→「新剧名 第01集」）。
    返回新的剧集文件夹。"""
    old = series_title(series)
    folder = series if safe_name(title) == series.name else make_series(root, safe_name(title), title)
    for ep in sorted(d for d in series.iterdir() if d.is_dir()) if folder != series else []:
        if (video := video_in(ep)) is not None:
            move_to(video, folder)
    save_json(folder, SERIES, {**(load_json(folder, SERIES) or {}), "title": title})
    for ep in sorted(d for d in folder.iterdir() if d.is_dir()):
        video, shown = video_in(ep), str((load_json(ep, INFO) or {}).get("title") or ep.name)
        if video is None or old == title or not ep.name.startswith(safe_name(old)):
            continue
        rest = ep.name[len(safe_name(old)):].strip()  # 「第01集」
        rest_shown = shown[len(old):].strip() if shown.startswith(old) else rest
        rename(root, video, safe_name(f"{title} {rest}"), f"{title} {rest_shown}".strip())
    return folder


def tidy_series(root: Path) -> int:
    """已有的剧名里还带着分类标签、连载状态的：照 series_name 改干净（以前起名的规则没去这些）。返回改了几部。"""
    done = 0
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.is_dir() and is_series(d) and (clean := series_name(series_title(d))) != series_title(d):
            try:
                retitle_series(root, d, clean)
                done += 1
            except OSError:
                continue
    return done


def make_series(root: Path, stem: str, title: str) -> Path:
    """建（或接着用）一个剧集文件夹：同名的剧接着用，同名的是单个视频就加 -2。"""
    path, n = root / stem, 2
    while path.exists() and not is_series(path):
        path, n = root / f"{stem}-{n}", n + 1
    path.mkdir(parents=True, exist_ok=True)
    if not is_series(path):
        save_json(path, SERIES, {"title": title})
    return path


def move_to(video: Path, parent: Path) -> Path:
    """把一个视频的整个文件夹挪到 parent 下（剧集文件夹，或 videos 本身 = 拿出来单放）；同名的加 -2。
    brief.json 里记的路径跟着改，挪空了的剧集文件夹删掉。返回新的视频路径。"""
    video, parent = video.resolve(), parent.resolve()  # brief.json 里记的是绝对路径：相对路径对不上
    old = video.parent
    if old.parent == parent:
        return video
    folder = folder_for(parent, old.name)
    shutil.move(str(old), str(folder))
    new = folder / f"{folder.name}{video.suffix}"
    if new.name != video.name:
        (folder / video.name).rename(new)
    if (folder / BRIEF).exists():
        _repath(folder / BRIEF, {str(old / video.name): str(new), str(old): str(folder)})
    left = old.parent
    if is_series(left) and not any(d.is_dir() and not d.name.startswith(".") for d in left.iterdir()):
        shutil.rmtree(left, ignore_errors=True)
    return new


def holder_of(video: Path) -> Path:
    """删这个视频时要挪走的文件夹：它自己的文件夹；剧集里的最后一集 = 整个剧集文件夹（不留空壳）。"""
    series = series_of(video)
    if series is None:
        return video.parent
    others = [d for d in series.iterdir() if d.is_dir() and not d.name.startswith(".") and d != video.parent]
    return video.parent if others else series


def video_id(video: Path) -> str:
    """视频编号：相对视频库的路径（「名字/名字.mp4」，剧集里的是「剧名/那一集/文件」）。"""
    return "/".join(video.parts[-3 if series_of(video) else -2:])


PREFIX_MIN = 6  # 名字只写了前半截时，至少这么多个字才认
_LOOSE = re.compile(r"[\W_]+", re.UNICODE)  # 比名字时不看的：标点、引号、撇号、空白（’ 和 ' 算一样）


def loose(text: str) -> str:
    """比视频名用：NFKC、大小写不分，只留字和数字（模型抄名字时常把 ’ 写成 '、全角写成半角）。"""
    return _LOOSE.sub("", unicodedata.normalize("NFKC", text).casefold())


def by_name(root: Path, name: str) -> Path | None:
    """按名字找视频库里的视频（写的是完整路径也只看最后的文件名）：名字只差标点、引号的也算，只写了前半截也算；
    正好一个对上才给。"""
    want = loose(Path(name).stem if Path(name).suffix else Path(name).name)
    if not want:
        return None
    names = [(v, loose(v.stem)) for v in videos(root)]
    hits = [v for v, n in names if n == want]
    if not hits and len(want) >= PREFIX_MIN:  # 只写了前半截（标题后面的 #话题 没抄）
        hits = [v for v, n in names if n.startswith(want)]
    return hits[0] if len(hits) == 1 else None


def videos(root: Path) -> list[Path]:
    """视频库里下好的视频（有 info.json 的），新的在前。"""
    out: list[tuple[float, Path]] = []
    for d in folders(root):
        try:
            if (v := video_in(d)) is not None:
                out.append(((d / INFO).stat().st_mtime, v))
        except OSError:  # 没 info.json（还没下完），或列的同时正被删掉 / 挪走
            continue
    return [v for _, v in sorted(out, key=lambda t: t[0], reverse=True)]


def info_of(video: Path) -> Path:
    return video.parent / INFO


WIDE_COVER, TALL_COVER = "封面-横版.jpg", "封面-竖版.jpg"  # 带大字标题的封面（auto_edit/covers）：4:3、3:4


def titled_covers(video: Path) -> list[str]:
    """这个视频配好的封面图：[横版, 竖版]；没配过是空的。"""
    pair = [video.parent / WIDE_COVER, video.parent / TALL_COVER]
    return [str(p) for p in pair] if all(p.is_file() for p in pair) else []


def cover_of(video: Path) -> Path:
    return video.parent / COVER


def picked_cover(video: Path) -> bool:
    """封面是用户自己挑的（图片查看器的「设为视频封面」）：优先于自动挑的分镜图。"""
    try:
        return bool(json.loads(info_of(video).read_text(encoding="utf-8")).get("cover_picked")) and cover_of(video).is_file()
    except (OSError, ValueError):
        return False


def set_cover(video: Path, image: Path) -> None:
    """把一张图设为视频封面：存成 cover.jpg，info.json 记下是挑过的。"""
    from PIL import Image
    with Image.open(image) as im:
        im.convert("RGB").save(cover_of(video), "JPEG", quality=90)
    info_file = info_of(video)
    was = info_file.stat() if info_file.exists() else None
    save_json(video.parent, INFO, (load_json(video.parent, INFO) or {}) | {"cover_picked": True})
    if was is not None:  # 列表按 info.json 的时间排：换封面不该把视频挪到最前面
        os.utime(info_file, ns=(was.st_atime_ns, was.st_mtime_ns))


def in_library(root: Path, video: Path) -> bool:
    """这个视频是视频库里的（videos/名字/名字.mp4，或剧集里的 videos/剧名/名字/名字.mp4），不是别处的。"""
    try:
        folder, base = video.resolve().parent, root.resolve()
    except OSError:
        return False
    return folder.parent == base or (folder.parent.parent == base and is_series(folder.parent))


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
    return [b.parent for b in sorted(briefs(root), key=lambda f: f.stat().st_mtime, reverse=True)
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
    """删东西是挪进回收站（找得回来），还是直接删掉。"""
    return sys.platform == "darwin" and (Path.home() / ".Trash").is_dir()


def trash(path: Path) -> Path | None:
    """删掉：Mac 上挪进回收站（删错了还能捡回来），返回它在回收站里的位置（撤销用）；别处直接删，返回 None。"""
    bin_ = Path.home() / ".Trash"
    if to_trash():
        target, n = bin_ / path.name, 2
        while target.exists():
            target, n = bin_ / f"{path.name} {n}", n + 1
        try:
            shutil.move(str(path), str(target))
            return target
        except OSError:
            pass
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)
    return None


def untrash(binned: Path, back: Path) -> Path:
    """撤销删除：从回收站挪回原来的地方（那里又有了同名的就加 -2）。回收站里已经没有了抛 FileNotFoundError。"""
    if not binned.exists():
        raise FileNotFoundError("回收站里已经没有它了（可能清空过），找不回来了")
    to = back if not back.exists() else folder_for(back.parent, back.name)
    shutil.move(str(binned), str(to))
    if to != back and (to / BRIEF).exists():
        _repath(to / BRIEF, {str(back): str(to)})
    return to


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
            if olds:  # 分析过几次的：用最新那次，旧的挪进回收站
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
    for folder in sorted(d for d in root.iterdir() if d.is_dir() and (d / INFO).exists()):
        video = video_in(folder)  # 以前同名的第二个：文件夹加了 -2，文件还叫原名，两个视频叫同一个名字
        if video is not None and video.stem != folder.name:
            new = folder / f"{folder.name}{video.suffix}"
            try:
                video.rename(new)
            except OSError:
                continue
            if (folder / BRIEF).exists():
                _repath(folder / BRIEF, {str(video): str(new)})
    return moved


_NUMBERED = re.compile(r"^(.+?) \((\d+)\)$")


def group_numbered(root: Path) -> int:
    """以前一次挑了好几个下的视频（「标题 (1)」「标题 (2)」……，同一个标题至少两个）归进一个剧集文件夹，
    各集叫「剧名 第01集」。返回归了几个。"""
    groups: dict[str, list[tuple[int, Path]]] = {}
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.is_dir() and not is_series(d) and (m := _NUMBERED.match(d.name)) and (video := video_in(d)) is not None:
            groups.setdefault(m[1], []).append((int(m[2]), video))
    moved = 0
    for title, eps in groups.items():
        if len(eps) < 2:
            continue
        name = series_name(title)
        try:
            series = make_series(root, name, name)
            width = max(2, len(str(max(n for n, _ in eps))))
            for n, video in sorted(eps):
                new = move_to(video, series)
                stem = f"{name} 第{n:0{width}d}集"
                rename(root, new, stem, f"{name} 第{n}集")
                moved += 1
        except OSError:
            continue
    return moved


def title_of(video: Path) -> str:
    """剪好的视频叫什么：助手的录像用录像的名字（旁边同名的 .json），别的视频用文件名（下载的视频文件名就是标题）。"""
    try:
        title = str(json.loads(video.with_suffix(".json").read_text(encoding="utf-8")).get("title") or "").strip()
    except (OSError, ValueError, AttributeError):
        title = ""
    return title or video.stem


def silent_grids(brief: dict) -> tuple[bytes, ...]:
    """没人说话的视频：分镜网格图，写总结时照着画面写；有人说话的不给。"""
    if not video_summary.silent(brief.get("shots") or []):
        return ()
    return tuple(Path(g).read_bytes() for g in video_summary.spread(brief.get("grids") or []) if Path(g).is_file())
