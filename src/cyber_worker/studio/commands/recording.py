"""助手的录像（视频页第二栏）和剪好的视频（第三栏）：在文件夹里显示、删、导出分享、核对剪了哪里。"""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.media import watch_stats
from cyber_worker.engine import fuzzy
from cyber_worker.engine.units import file_size
from cyber_worker.studio.commands import Done, command, page_command, route, state

RID = {"type": "string", "description": "录像的名字（先查 recordings），重名的后面加上时间：「名字 12-16 12:38」"}
EID = {"type": "string", "description": "剪好的视频的名字（先查 edits），重名的后面加上时间：「名字 12-15 23:03」"}


AT = re.compile(r"(?:(\d{4}-)?(\d{1,2}-\d{1,2})\s*)?(\d{1,2}:\d{2})")


def _when(it: dict) -> str:
    """「12-16 12:38」：重名的靠它分开。"""
    return str(it.get("started") or it.get("at") or "")[5:16].replace("T", " ")


def _length(seconds) -> str:
    s = int(seconds or 0)
    return f"{s // 60} 分 {s % 60} 秒" if s >= 60 else f"{s} 秒"


def _watched(it: dict) -> str:
    said = watch_stats.describe(it["watch"])
    return f"，{said}" if said else ""


@state("recordings", "助手的录像")
def show_recordings(ctx) -> str:
    from cyber_worker.studio.routes import recordings
    items = recordings.list_recordings(ctx.request)["items"]
    return "\n".join(f"- {it['title'] or it['game']}" + (f" 第 {it['round']} 局" if it["round"] else "")
                     + f"（{_when(it) or it['day'][5:]}，{_length(it['seconds'])}"
                     + f"，{file_size(it['bytes'])}"
                     + (f"，{it['topic']}" if it["topic"] else "") + _watched(it) + "）" for it in items) or "还没有录像"


@state("edits", "剪好的视频")
def show_edits(ctx) -> str:
    from cyber_worker.studio.routes import edited_videos
    items = edited_videos.list_edits(ctx.request)["items"]
    return "\n".join(f"- {it['title']}（{_when(it)}，{_length(it['seconds'])}"
                     + f"，原片 {_length(it['source_seconds'])}，{file_size(it['bytes'])}"
                     + (f"，封面标题「{it['cover_title']}」" if it["cover_title"] else "")
                     + _watched(it) + "）" for it in items) or "还没有剪好的视频"


def _known(rows: list[dict], given: str, what: str) -> str:
    """页面给的是编号，助手给的是名字（重名时带时间）：两样都认，找到那一个。"""
    if any(r["id"] == given for r in rows):
        return given
    at = AT.search(given)
    name = (given[:at.start()] + given[at.end():] if at else given).strip(" （）()，,")
    if at:
        rows = [r for r in rows if _when(r).endswith(at[3].zfill(5)) and (not at[2] or at[2] in _when(r))]
    hits = [r for r in rows if r.get("title") == name] or [r for r in rows if name in (r.get("title") or "")]
    if not hits:
        near = fuzzy.hint(name, fuzzy.rank(name, [r.get("title") or "" for r in rows], limit=3))
        raise ValueError(f"没有这个{what}" + (f"。{near}" if near else "，先查清单"))
    if len(hits) > 1:
        raise ValueError(f"有 {len(hits)} 个{what}对得上，名字后面加上时间：" + "、".join(_when(r) for r in hits[:10]))
    return hits[0]["id"]


def recording_id(ctx, given: str) -> str:
    from cyber_worker.studio.routes import recordings
    return _known(recordings.list_recordings(ctx.request)["items"], given, "录像")


def edit_id(ctx, given: str) -> str:
    from cyber_worker.studio.routes import edited_videos
    return _known(edited_videos.list_edits(ctx.request)["items"], given, "剪好的视频")


def _changed(ctx) -> None:
    ctx.st.hub.publish({"type": "recording_saved"})  # 视频页跟着刷新


@command("recording.reveal", "在文件夹里显示一段录像（不写 = 打开录像文件夹；path = 导出的那个文件）", params={
    "properties": {"id": RID, "path": {"type": "string", "description": "分享导出的文件"}}})
def reveal(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import recordings
    if a.get("path"):
        route(recordings.reveal_file, ctx.request, recordings.RevealFileBody(path=a["path"]))
    else:
        route(recordings.reveal_route, ctx.request, recordings.RevealBody(id=recording_id(ctx, a["id"]) if a.get("id") else None))
    return Done([], "在文件夹里打开了")


def bin_recording(ctx, rid: str) -> Callable[[], None]:
    """一段录像（连同过程记录）挪进回收站；返回怎么挪回来。页面要不要刷新由调用方说。"""
    import datetime
    import shutil
    import uuid

    from cyber_worker.studio.routes import recordings
    video = route(recordings.resolve, ctx.request, rid)
    files = [f for f in [video] + [video.with_suffix(x) for x in recordings.SIDECARS] if f.exists()]
    # 目录名以删除时间结尾：过 TRASH_DAYS 天 studio 启动时清掉
    bin_ = ctx.st.trash / f"recording-{uuid.uuid4().hex[:6]}-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    bin_.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.move(str(f), str(bin_ / f.name))
    if video.parent.is_dir() and not any(video.parent.iterdir()):
        video.parent.rmdir()

    def back() -> None:
        video.parent.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.move(str(bin_ / f.name), str(f))
        shutil.rmtree(bin_, ignore_errors=True)
    return back


@command("recording.delete", "删掉一段录像（连同过程记录）。挪进回收站，几天内能撤销", risk="delete", params={
    "properties": {"id": RID}, "required": ["id"]})
def delete(ctx, a: dict) -> Done:
    rid = recording_id(ctx, a["id"])
    back = bin_recording(ctx, rid)
    _changed(ctx)

    def undo() -> None:
        back()
        _changed(ctx)
    return Done([{"label": "删掉录像", "before": Path(rid).stem, "after": ""}], "已删除这段录像", undo)


@command("recording.export", "把一段录像导出成带水印的视频（整局 / 最后 30 秒 / 精彩时刻），放进导出文件夹", params={
    "properties": {"id": RID,
                   "clip": {"type": "string", "enum": ["all", "last", "highlight"],
                            "enumNames": ["整局", "最后 30 秒", "精彩时刻"]},
                   "height": {"type": "integer", "enum": [1080, 720], "enumNames": ["1080p", "720p"]}},
    "required": ["id"]})
def export(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import recordings
    got = route(recordings.export_route, ctx.request, recordings.ExportBody(
        id=recording_id(ctx, a["id"]), clip=a.get("clip") or "all", height=a.get("height") or 1080))
    return Done([], f"已导出「{got['name']}」：{got['path']}", data=got)


page_command("recording.share", "打开分享窗口：选平台、看文案（用户直接说发到哪个平台的，用 to_review 写好就发，不用开它）",
             page="videos", params={"properties": {
                 "id": RID, "kind": {"type": "string", "enum": ["rec", "cut", "dl"],
                                       "enumNames": ["助手的录像", "剪好的视频", "下载的视频"]}},
                 "required": ["id"]})


@command("edit.reveal", "在文件夹里显示一个剪好的视频（不写 = 打开「剪好的视频」文件夹）", params={
    "properties": {"id": EID}})
def revealedit_id(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import edited_videos
    route(edited_videos.reveal_route, ctx.request, edited_videos.RevealBody(id=edit_id(ctx, a["id"]) if a.get("id") else None))
    return Done([], "在文件夹里打开了")


@command("edit.delete", "删掉一个剪好的视频（挪进回收站，原片不动）", risk="delete", params={
    "properties": {"id": EID}, "required": ["id"]})
def deleteedit_id(ctx, a: dict) -> Done:
    from cyber_worker.automation.media import library
    from cyber_worker.studio.routes import edited_videos
    folder = edited_videos.folder_of(ctx.request, edit_id(ctx, a["id"]))
    binned = library.trash(folder)
    ctx.st.hub.publish({"type": "edits"})

    def undo() -> None:  # 从回收站挪回来
        if binned is not None:
            library.untrash(binned, folder)
        ctx.st.hub.publish({"type": "edits"})
    return Done([{"label": "删掉剪好的视频", "before": folder.name, "after": ""}], "已删除剪好的视频（原片没动）",
                undo if binned else None)


@command("edit.cover", "换剪好的视频的封面：next 换一个标题 / 换一张画面，或者 lines 直接写标题", params={"properties": {
    "id": EID,
    "next": {"type": "string", "enum": ["title", "frame"], "enumNames": ["换一个标题", "换一张画面"]},
    "lines": {"type": "array", "items": {"type": "string"}, "maxItems": 2,
              "description": "封面上的大字，一两行，每行最多 6 个字：要勾人，说视频里真有的事"},
    "key": {"type": "string", "description": "标题里标成黄色的词，照抄 lines 里的字"}}, "required": ["id"]})
def dress(ctx, a: dict) -> Done:
    from cyber_worker.automation.media.auto_edit import covers
    from cyber_worker.engine import cover_title
    from cyber_worker.studio.routes import edited_videos
    folder = route(edited_videos.folder_of, ctx.request, edit_id(ctx, a["id"]))
    before = covers.load(folder)
    if before is None:
        raise ValueError("这个视频没有配封面（以前剪的都没有）：重新剪一次就会配上")
    meta, lines = dict(before), tuple(x for x in (str(t).strip() for t in a.get("lines") or []) if x)
    if lines:
        if any(cover_title.width(x) > cover_title.LINE_MAX for x in lines):
            raise ValueError("封面标题太长，字会很小：每行最多 6 个字，分成两行")
        key = str(a.get("key") or "")
        title = cover_title.CoverTitle(lines, key if any(key in x for x in lines) and key else lines[-1])
        meta["titles"] = [title.to_json(), *before["titles"]]
        meta["title"] = 0
    elif a.get("next") in ("title", "frame"):
        many = before["titles"] if a["next"] == "title" else before["frames"]
        if len(many) < 2:
            raise ValueError("没有别的标题可换了：用 lines 写一个新的" if a["next"] == "title" else "没有别的画面可换了")
        meta[a["next"]] = (before.get(a["next"], 0) + 1) % len(many)
    else:
        raise ValueError("写 next（title / frame），或者用 lines 写新标题")

    def put(m: dict) -> None:
        covers.save(folder, m)
        ctx.st.hub.publish({"type": "edits"})
    put(meta)
    was, now = " ".join(covers.current(before).lines), " ".join(covers.current(meta).lines)
    changed = [{"label": "封面标题", "before": was, "after": now}] if was != now else []
    return Done(changed, f"封面换好了，标题是「{now}」", lambda: put(before))


page_command("edit.review", "打开「核对剪了哪里」：剪后 / 原片对照、每一处剪了什么", page="", params={
    "properties": {"id": EID}, "required": ["id"]})
page_command("recording.filter", "助手的录像只看某一类（游戏名、任务类别）", page="videos", params={"properties": {
    "tag": {"type": "string", "description": "类别名；空字符串 = 全部"}}})
