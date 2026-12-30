"""给剪好的视频配封面：挑画面、起标题，出横版（4:3）和竖版（3:4）两张图片，跟视频放在同一个文件夹。

候选的画面、标题都记在 cover/cover.json：换标题、换画面、改字都不用重剪，马上重画（redraw）。"""
from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from cyber_worker.automation.media import cover, cover_art, library
from cyber_worker.automation.vision import faces
from cyber_worker.engine import cover_frame, cover_title
from cyber_worker.engine.cover_title import CoverTitle

FOLDER, META = "cover", "cover.json"
SAMPLES = 24      # 从片子里均匀取几张画面来挑
SHORTLIST = 5     # 按清晰度、有没有脸先挑几张，再认字、给模型看
ALIKE = 0.93      # 两张画面这么像就只留一张
SPARSE = 80       # 说的话、总结不到这么多字：起标题还要看画面
LOOK_SIDE = 640   # 给模型看的图最长边
FACE_WORTH = 0.6  # 有清楚的脸加多少分

Reader = Callable[[np.ndarray], list]  # 认画面上的字（ocr.Ocr.read）


def _tiny(img: np.ndarray) -> np.ndarray:
    v = cv2.resize(img, (16, 9), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    v -= v.mean()
    return v / (np.linalg.norm(v) or 1.0)


def sample(video: Path, n: int = SAMPLES) -> list[np.ndarray]:
    """从头到尾均匀取 n 张画面（BGR）。用 PyAV，只在子进程里调。"""
    import av
    out: list[np.ndarray] = []
    with av.open(str(video)) as src:
        stream = src.streams.video[0]
        total = float(src.duration or 0) / av.time_base
        for i in range(n):
            at = total * (i + 0.5) / n
            src.seek(int(at / float(stream.time_base or 1)), stream=stream)
            for f in src.decode(stream):
                if f.time is None or f.time >= at - 0.05:
                    out.append(f.to_ndarray(format="bgr24"))
                    break
    return out


def shortlist(frames: list[np.ndarray], n: int = SHORTLIST) -> list[tuple[np.ndarray, list[faces.Face]]]:
    """看得清、不重样的几张：清楚的、有脸的在前。frames 是 BGR。"""
    if not frames:
        return []
    sharp = [float(cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var()) for f in frames]
    top = max(sharp) or 1.0
    rows = []
    for f, s in zip(frames, sharp, strict=True):
        found = faces.find(f)
        size = max((q.h / f.shape[0] for q in found), default=0.0)
        ok = cover.has_content(Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)))
        rows.append(((ok, (s / top) ** 0.5 + (FACE_WORTH * min(1.0, size / 0.25) if found else 0)), f, found))
    rows.sort(key=lambda r: r[0], reverse=True)
    kept: list[tuple[np.ndarray, list[faces.Face]]] = []
    for _, f, found in rows:
        if len(kept) < n and all(float(_tiny(f) @ _tiny(g)) < ALIKE for g, _ in kept):
            kept.append((f, found))
    return kept


def _jpeg(img: np.ndarray, side: int) -> bytes:
    k = min(1.0, side / max(img.shape[:2]))
    out = io.BytesIO()
    Image.fromarray(cv2.cvtColor(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)) \
        .save(out, "JPEG", quality=85)
    return out.getvalue()


def make(out: Path, frames: list[np.ndarray], name: str, content: str, ask: cover_title.Ask | None = None,
         look: cover_frame.Look | None = None, read: Reader | None = None) -> bool:
    """frames：剪好的视频里均匀取的画面（BGR）。没有一张能用就不配。"""
    picked = shortlist(frames)
    if not picked:
        return False
    choice = cover_frame.choose([_jpeg(f, LOOK_SIDE) for f, _ in picked], name, look)
    folder = out / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in choice.order:
        img, found = picked[i]
        h, w = img.shape[:2]
        file = f"{i + 1}.jpg"
        (folder / file).write_bytes(_jpeg(img, max(h, w)))
        words = read(img) if read is not None else []
        rows.append({"file": file, "faces": [_part(f, w, h) for f in found], "text": [_part(b, w, h) for b in words],
                     "subject": choice.subjects.get(i)})
    clear = [r for r in rows if not cover_art.cluttered(_shot(folder, r))]
    rows = clear + [r for r in rows if r not in clear]  # 满是字的画面放最后
    if len(content) < SPARSE and choice.saw:  # 没人说话的片子：照画面里的事起标题
        content = f"{content}\n画面里：{choice.saw}".strip()
    titles = cover_title.write(name, content, ask)
    save(out, {"title": 0, "frame": 0, "titles": [t.to_json() for t in titles], "frames": rows})
    return True


def _part(b, w: int, h: int) -> list[float]:
    return [round(v, 4) for v in (b.x / w, b.y / h, b.w / w, b.h / h)]


def _shot(folder: Path, row: dict) -> cover_art.Shot:
    with Image.open(folder / row["file"]) as im:
        image = im.convert("RGB")
    sub = row.get("subject")
    return cover_art.Shot(image, tuple(tuple(x) for x in row.get("faces") or []), tuple(tuple(x) for x in row.get("text") or []),
                          tuple(sub) if sub else None)


def load(out: Path) -> dict | None:
    """这个剪好的视频的封面记录；没配过是 None。"""
    try:
        meta = json.loads((out / FOLDER / META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) and meta.get("frames") else None


def current(meta: dict) -> CoverTitle:
    titles = meta.get("titles") or []
    return CoverTitle.from_json(titles[meta.get("title", 0) % len(titles)]) if titles else CoverTitle(())


def save(out: Path, meta: dict) -> None:
    """记下选的标题、画面，照着重画两张。"""
    shot = _shot(out / FOLDER, meta["frames"][meta.get("frame", 0) % len(meta["frames"])])
    for file, size in ((library.WIDE_COVER, cover_art.WIDE), (library.TALL_COVER, cover_art.TALL)):
        cover_art.draw(shot, current(meta), size).save(out / file, "JPEG", quality=92)
    (out / FOLDER / META).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

