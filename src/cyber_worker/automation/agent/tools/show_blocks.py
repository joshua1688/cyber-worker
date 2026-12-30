"""show kind=blocks：把积木里的图引用换成真的图，做成一张卡片。

积木的形状已经由 engine.planner.blocks.check 理顺了；这里只管图：视频镜头（分析过的视频）、截图库里的图、
本机图片文件（先拷进图片库）。所有图按出现的顺序排进卡片的 pics，积木里的引用换成 {"pic": 序号, tag, caption, mark}，
页面画积木、点图打开同一个查看器，前后翻得到这张卡片里所有的图。
"""
from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

from cyber_worker.automation.agent.tools.media import ANALYSED_SHOWN, VIDEO_OUT, video_card
from cyber_worker.automation.media import captures, library
from cyber_worker.engine.planner import blocks as block_rules
from cyber_worker.engine.shown import for_user

SOURCE_NAMES = {"capture": "截图", "web": "原图", "file": "本机图片", "chat": "你发来的图"}


def _shot_set(rt, cache: dict, name: str) -> dict | None:
    """一个分析过的视频（名字没写就是最近的）：镜头号 → 镜头。"""
    if name in cache:
        return cache[name]
    folder = rt._brief_folder(name)
    got = None
    if folder is not None:
        brief = json.loads((folder / library.BRIEF).read_text(encoding="utf-8"))
        base = video_card(brief, folder, Path(rt.video_dir or VIDEO_OUT), None)
        got = {"folder": folder, "rel": base["folder"], "title": base["title"],
               "pics": {r["n"]: r for r in base["shots"] if r["image"] and not r.get("repeat")}}
    cache[name] = got
    return got


def _capture_pic(root: Path, rel: str) -> dict:
    info = captures.meta(root, rel)
    where = info.get("where", "")
    if where and info.get("source") == "file":  # 本机图片：只写文件名
        where = Path(where).name
    elif where and info.get("source") == "web":  # 网页原图：只写哪个网站
        where = urllib.parse.urlsplit(where).hostname or ""
    kind = "长截图" if info.get("long") else SOURCE_NAMES.get(info.get("source", ""), "")
    about = [x for x in (kind, where,
                         f"{info['w']}×{info['h']}" if info.get("w") else "", info.get("at", "")) if x]
    pic = {"store": "captures", "image": rel, "source": info.get("source", "capture"), "about": " · ".join(about),
           "w": info.get("w"), "h": info.get("h")}  # 页面按宽高先占好位置，图到了不把字顶开
    if info.get("long"):
        pic["long"] = True
    if info.get("from"):
        pic["from"] = info["from"]
        if info.get("box"):
            pic["box"] = info["box"]
    return pic


WORDS = ("title", "text", "caption", "tag", "note", "who", "quote", "label", "value", "delta", "time")


def _plain(x):
    """卡片上给人看的字去掉内部参数（编号、工具名等）；链接网址不动。"""
    if isinstance(x, list):
        return [_plain(v) for v in x]
    if isinstance(x, dict):
        return {k: for_user(v, strict=False) if k in WORDS and isinstance(v, str) else _plain(v) for k, v in x.items()}
    return x


def build(rt, a: dict) -> tuple[dict | None, str]:
    """做卡片：成了回 (卡片, "")，不成回 (None, 给模型看的原因)。"""
    tree = a.get("blocks") or []
    root = Path(rt.capture_dir or "user_data/captures")
    sets: dict = {}
    pics: list[dict] = []
    seen: dict[tuple, int] = {}
    key: tuple
    missing: list[str] = []
    bad: list[str] = []
    for ref in block_rules.image_refs(tree):
        pic = None
        if "shot" in ref:
            name = str(ref.get("video") or a.get("video") or "")
            got = _shot_set(rt, sets, name)
            if got is None:
                missing.append(name or "最近分析的视频")
                continue
            r = got["pics"].get(ref["shot"])
            if r is None:
                bad.append(f"镜头 {ref['shot']} 不在「{got['title']}」里")
                continue
            key = ("shot", str(got["folder"]), ref["shot"])
            pic = {"store": "videos", "image": r["image"], "n": r["n"], "start": r.get("start", 0),
                   "text": r.get("text", ""), "turns": r.get("turns"), "folder": got["rel"], "video": got["title"]}
            rt._last_brief = got["folder"]  # 正在给用户看的视频：接着问就是它
        else:
            try:
                rel = ref["capture"] if "capture" in ref else captures.import_file(root, ref["file"])
                captures.resolve(root, rel)
            except captures.CaptureError as e:
                bad.append(str(e))
                continue
            key = ("captures", rel)
            pic = _capture_pic(root, rel)
        if key not in seen:
            seen[key] = len(pics)
            pics.append({k: v for k, v in pic.items() if v not in (None, "")})
        at = seen[key]
        extra = {k: ref[k] for k in ("tag", "caption", "mark") if k in ref}
        ref.clear()
        ref.update({"pic": at, **extra})
    if missing:
        names = "、".join(f.name for f in rt._analysed()[:ANALYSED_SHOWN]) or "没有"
        return None, (f"show 失败：没对上是哪个视频（「{'」「'.join(dict.fromkeys(missing))}」）。做过视频分析的有：{names}。"
                      "video 写其中一个的名字")
    if bad:
        why = "；".join(dict.fromkeys(bad))[:400]
        return None, f"show 失败：{why}。图用工具给你的镜头号、截图编号，或本机图片的完整路径"
    card = {"kind": "show", "view": "blocks", "heading": for_user(str(a.get("title") or "")[:60], strict=False),
            "blocks": _plain(tree), "pics": pics}
    return card, ""
