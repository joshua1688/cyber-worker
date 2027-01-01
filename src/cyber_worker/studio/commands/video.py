"""下载的视频：挑网页里的视频、改名、整理剧集、删。"""
from __future__ import annotations

import json
from collections.abc import Callable
from functools import partial
from pathlib import Path

from cyber_worker.automation.media import library, watch_stats
from cyber_worker.engine import fuzzy
from cyber_worker.engine.units import file_size
from cyber_worker.studio.commands import Done, command, page_command, route, state

SUMMARY_MAX = 200  # 每个视频的总结给模型看多少字：够回答「讲了什么」，几十个视频也不撑爆


def videos(ctx) -> list:
    return library.videos(ctx.st.user_data / "videos")


def named(ctx, name: str | None, vid: str = ""):
    """按名字找下载的视频（页面上点的带编号 id = 文件夹/文件名，直接认）。"""
    if vid:
        from cyber_worker.studio.routes.videos import resolve
        return route(resolve, ctx.request, vid)
    name = str(name or "").strip()
    found = videos(ctx)
    hits = [v for v in found if v.stem == name] or [v for v in found if name and name in v.stem]
    if not hits:
        near = fuzzy.hint(name, fuzzy.rank(name, [v.stem for v in found], limit=3))
        raise ValueError(f"没有叫「{name}」的视频" + (f"。{near}" if near else "（先查 videos）"))
    if len(hits) > 1:
        raise ValueError("有好几个对得上：" + "、".join(f"「{v.stem}」" for v in hits[:5]) + "，先 ask_user 问是哪一个")
    return hits[0]


def shots_of(folder) -> int:
    """分析出来几个分镜（切回去的不算）：问「几个镜头」直接答，不用再去视频里找。"""
    try:
        shots = json.loads((folder / "brief.json").read_text(encoding="utf-8")).get("shots") or []
    except (OSError, ValueError, AttributeError):
        return 0
    return len([r for r in shots if not r.get("repeat")])


def length_of(folder) -> str:
    """视频多长（下载时记下的；没记就空）：问「最长的」「多长」时用。"""
    try:
        sec = float(json.loads((folder / "info.json").read_text(encoding="utf-8")).get("seconds") or 0)
    except (OSError, ValueError, AttributeError):
        return ""
    if not sec:
        return ""
    h, m, s = int(sec // 3600), int(sec % 3600 // 60), int(sec % 60)
    return f"，时长 {h}:{m:02d}:{s:02d}" if h else f"，时长 {m}:{s:02d}"


def summary_of(folder) -> str:
    """视频分析时写的总结（视频文件夹里的 summary.json）：有就接在这一行后面。"""
    try:
        overall = str(json.loads((folder / "summary.json").read_text(encoding="utf-8")).get("overall") or "").strip()
    except (OSError, ValueError, AttributeError):
        return ""
    return f"\n  总结：{overall[:SUMMARY_MAX]}" if overall else ""


def watched(video: Path) -> str:
    """看过几次、多喜欢（没看过就空）。"""
    said = watch_stats.describe(watch_stats.summary(watch_stats.file_of(video), _info(video.parent).get("seconds")))
    return f"，{said}" if said else ""


def _info(folder) -> dict:
    return library.load_json(folder, library.INFO) or {}


ORIGIN = (("author", "作者 {}"), ("published", "{} 发布"), ("plays", "播放 {}"), ("likes", "点赞 {}"), ("comments", "评论 {}"))


def origin_of(folder) -> str:
    """下载时原网站上写的作者、播放量（网站没写就空）。"""
    got = _info(folder).get("origin") or {}
    parts = [text.format(got[k]) for k, text in ORIGIN if got.get(k) is not None]
    return f"，原网站上（下载时）：{'、'.join(parts)}" if parts else ""


def series_lines(found: list[Path]) -> list[str]:
    """看过的剧：各集合起来的观看数据。"""
    groups: dict[Path, list[Path]] = {}
    for v in found:
        if (s := library.series_of(v)) is not None:
            groups.setdefault(s, []).append(v)
    out = []
    for s, eps in groups.items():
        lengths = [float(_info(v.parent).get("seconds") or 0) for v in eps]
        parts = [watch_stats.summary(watch_stats.file_of(v), n) for v, n in zip(eps, lengths, strict=True)]
        if said := watch_stats.describe(watch_stats.combine(parts, sum(lengths))):
            out.append(f"- 整部剧「{library.series_title(s)}」（{len(eps)} 集合计）：{said}")
    return out


COUNTED_FROM = "（看过几次从 2026-12-30 起才记，没写的 = 那以后没看过）"


@state("videos", "下载的视频")
def show(ctx) -> str:
    found = videos(ctx)
    lines = [f"- {v.stem}（{file_size(v.stat().st_size)}" + length_of(v.parent)
             + (f"，做过视频分析（{shots_of(v.parent)} 个分镜）：video_find 的 video 写这个名字就行"
                if (v.parent / "brief.json").exists() else "")
             + ("，还没有总结：问讲了什么就用 video_brief，它只补写总结（十几秒），不重新分析"
                if (v.parent / "brief.json").exists() and not (v.parent / "summary.json").exists() else "")
             + ("，名字是下载时自动起的、不是真标题（知道讲什么就可以提议改名）" if library.auto_named(v.stem) else "")
             + (f"，在剧集「{library.series_title(s)}」里" if (s := library.series_of(v)) else "")
             + watched(v) + origin_of(v.parent)
             + f"）文件：{v}" + summary_of(v.parent) for v in found]
    return "\n".join([COUNTED_FROM, *series_lines(found), *lines]) if lines else "还没有下载的视频"


def changed(ctx) -> None:
    ctx.st.hub.publish({"type": "video_queue"})  # 视频页跟着刷新


@command("video.pick", "网页里找到好几个视频、正在等用户挑时，照用户说的挑", params={"properties": {
    "which": {"description": "要第几个的列表，从 1 数，如 [1, 3]；都要写 \"all\""}}, "required": ["which"]})
def pick(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import queue_for
    q = queue_for(ctx.st)
    item = next((i for i in q.items if i.status == "choose"), None)
    if item is None:
        raise ValueError("现在没有在等挑的视频")
    which = a.get("which")
    if which == "all" or which == ["all"]:
        picked = list(item.choices)
    else:
        nums = which if isinstance(which, list) else [which]
        try:
            picked = [item.choices[int(str(n)) - 1] for n in nums if 1 <= int(str(n)) <= len(item.choices)]
        except (TypeError, ValueError):
            picked = []
    if not picked:
        raise ValueError(f"which 要写第几个（1 到 {len(item.choices)}），或者 \"all\"")
    q.pick(item.id, [c["url"] for c in picked])
    return Done([], f"开始下载挑中的 {len(picked)} 个视频")


NAME = {"type": "string", "description": "现在的视频名（先查 videos）"}
VID = {"type": "string", "description": "视频的编号（页面上用的，助手写 name）"}


@command("video.rename", "给下载的视频改名", params={"properties": {
    "name": NAME, "id": VID, "title": {"type": "string", "description": "新名字"}}, "required": ["title"]})
def rename(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import rename_video, tell_moved
    video, root = named(ctx, a.get("name"), a.get("id", "")), ctx.st.user_data / "videos"
    try:
        old = json.loads((video.parent / "info.json").read_text(encoding="utf-8")).get("title") or video.stem
    except (OSError, ValueError, AttributeError):
        old = video.stem
    new = rename_video(root, video, str(a.get("title") or ""))
    tell_moved(ctx.st, video, new)
    title = " ".join(str(a.get("title") or "").split())[:200]
    changed(ctx)

    def undo() -> None:
        tell_moved(ctx.st, new, rename_video(root, new, old))
        changed(ctx)
    return Done([{"label": "视频名", "before": old, "after": title}], f"视频「{old}」改名叫「{title}」了", undo)


@command("video.series", "整理剧集：把几个下载的视频放进一部剧的文件夹（视频页上叠成一张卡片，点开是各集）。"
         "集数顺序要改就再用 video.rename 改成「剧名 第01集」这样", params={"properties": {
             "names": {"description": "视频名的列表（先查 videos）"},
             "name": {"type": "string", "description": "只有一个视频时也可以写这个"},
             "series": {"type": "string", "description": "剧名，不带「第几集」；写空 = 拿出来单放"}}})
def series(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import tell_moved
    root = ctx.st.user_data / "videos"
    raw = a.get("names")
    names: list = raw if isinstance(raw, list) else [raw or a.get("name")]
    found = list(dict.fromkeys(named(ctx, n) for n in names if str(n or "").strip()))
    if not found:
        raise ValueError("names 写要整理的视频名（先查 videos）")
    title = library.series_name(" ".join(str(a.get("series") or "").split())[:60])
    target = library.make_series(root, library.safe_name(title), title) if title else root
    before = [(v, v.parent.parent, library.series_title(v.parent.parent) if library.series_of(v) else "") for v in found]
    moved = [library.move_to(v, target) for v in found]
    for v, new in zip(found, moved, strict=True):
        tell_moved(ctx.st, v, new)
    changed(ctx)

    def undo() -> None:  # 挪回原来的地方（原来的剧集文件夹挪空删了就再建）
        for new, (_, parent, old_title) in zip(moved, before, strict=True):
            home = library.make_series(root, parent.name, old_title) if old_title else root
            tell_moved(ctx.st, new, library.move_to(new, home))
        changed(ctx)
    where = f"放进了剧集「{title}」" if title else "拿出来单放了"
    return Done([{"label": "剧集", "before": "", "after": f"{v.stem} → {title or '单放'}"} for v in found],
                f"{len(found)} 个视频{where}", undo)


@command("video.delete", "删掉一个下载的视频（连同分镜、文字稿）。"
         + ("删了是挪进回收站，删错了能从回收站找回来，确认时照这样说" if library.to_trash()
            else "删了就找不回来，确认时照这样说"), risk="delete",
         params={"properties": {"name": NAME, "id": VID}})
def delete(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import remove_video
    video = named(ctx, a.get("name"), a.get("id", ""))
    binned, folder = remove_video(video)
    changed(ctx)

    def undo() -> None:  # 从回收站挪回视频库
        if binned is not None:
            library.untrash(binned, folder)
        changed(ctx)
    where = "挪进了回收站（卡片上能撤销）" if binned else "删掉了"
    return Done([{"label": "删掉视频", "before": video.stem, "after": ""}], f"视频「{video.stem}」{where}",
                undo if binned else None)


@command("video.download", "下载一个视频链接（视频页右上角「下载视频」）。助手自己下载用 video_download", agent=False,
         params={"properties": {"url": {"type": "string", "description": "视频链接"}}})
def download(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import DownloadBody
    from cyber_worker.studio.routes.videos import download as start
    url = str(a.get("url") or "").strip()
    route(start, ctx.request, DownloadBody(urls=[url] if url else []))
    changed(ctx)
    return Done([], "开始下载了")


@command("video.stop", "停下正在下载的视频（不写 id = 全部停下）", params={"properties": {
    "id": {"type": "string", "description": "下载队列里那一项的编号；不写 = 全部"}}})
def stop(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.videos import StopBody
    from cyber_worker.studio.routes.videos import stop as halt
    route(halt, ctx.request, StopBody(id=a.get("id") or None))
    return Done([], "停下了")


@command("video.reveal", "在文件夹里显示下载的视频（不写 = 打开「下载的视频」文件夹）", params={"properties": {
    "name": NAME, "id": VID}})
def reveal(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.recordings import reveal as show_file
    from cyber_worker.studio.routes.videos import root_of
    if a.get("name") or a.get("id"):
        show_file(named(ctx, a.get("name"), a.get("id", "")).parent)
    else:
        root = root_of(ctx.request)
        root.mkdir(parents=True, exist_ok=True)
        show_file(root)
    return Done([], "在文件夹里打开了")


KINDS = {"dl": "下载的视频", "rec": "助手的录像", "cut": "剪好的视频"}


def _picked(ctx, a: dict) -> list[tuple[str, str]]:
    """要删的几个：（哪一栏, 编号）。页面给编号；助手写名字，写剧名就是整部剧。"""
    from cyber_worker.studio.commands.recording import edit_id, recording_id
    out = [(kind, vid) for kind, _, vid in (str(key).partition(":") for key in a.get("ids") or [])]
    kind = a.get("kind") or "dl"
    found = videos(ctx) if a.get("names") and kind == "dl" else []
    for name in (str(n).strip() for n in a.get("names") or []):
        if kind == "dl":
            series = [v for v in found if (s := library.series_of(v)) and library.series_title(s) == name]
            out += [("dl", library.video_id(v)) for v in series or [named(ctx, name)]]
        else:
            out.append((kind, (recording_id if kind == "rec" else edit_id)(ctx, name)))
    if not out or any(k not in KINDS or not vid for k, vid in out):
        raise ValueError("没说要删哪几个：names 写视频的名字")
    return list(dict.fromkeys(out))


def _bin(ctx, kind: str, vid: str) -> Callable[[], object] | None:
    """挪走一个，返回怎么挪回来；没有回收站、直接删了是 None。"""
    from cyber_worker.studio.commands.recording import bin_recording
    from cyber_worker.studio.routes import edited_videos
    from cyber_worker.studio.routes.videos import remove_video, resolve
    if kind == "rec":
        return bin_recording(ctx, vid)
    if kind == "cut":
        folder = route(edited_videos.folder_of, ctx.request, vid)
        binned = library.trash(folder)
    else:
        binned, folder = remove_video(route(resolve, ctx.request, vid))
    return partial(library.untrash, binned, folder) if binned else None


@command("video.trash", "一次删掉好几个视频（视频页「管理」；下载的、录像、剪好的都行）。挪进回收站，能一起撤销",
         risk="delete", params={"properties": {
             "names": {"type": "array", "items": {"type": "string"},
                       "description": "要删的名字（先查 videos / recordings / edits），下载的写剧名 = 整部剧"},
             "kind": {"type": "string", "enum": list(KINDS), "enumNames": list(KINDS.values()),
                      "description": "names 是哪一栏的，不写 = 下载的视频"},
             "ids": {"type": "array", "items": {"type": "string"}, "description": "页面上用的编号"}}})
def trash_many(ctx, a: dict) -> Done:
    backs: list[Callable[[], object] | None] = []
    failed: list[str] = []
    picked = _picked(ctx, a)

    def tell() -> None:
        changed(ctx)
        for event in ("edits", "recording_saved"):
            ctx.st.hub.publish({"type": event})
    for kind, vid in picked:  # 一个删不掉不耽误别的
        try:
            backs.append(_bin(ctx, kind, vid))
        except (ValueError, OSError):
            failed.append(Path(vid).stem)
    tell()
    if not backs:
        raise ValueError("一个都没删成：可能已经删掉了，刷新页面再看看")

    def undo() -> None:  # 倒着放回去：最后一集是连剧集文件夹一起挪走的，要先回来
        lost = 0
        for back in reversed(backs):
            try:
                if back:
                    back()
            except OSError:
                lost += 1
        tell()
        if lost:
            raise ValueError(f"有 {lost} 个找不回来了，回收站可能清空过；别的都放回来了")
    say = f"删掉了 {len(backs)} 个视频" + (f"，{len(failed)} 个没删成：{'、'.join(failed[:3])}" if failed else "")
    return Done([{"label": "删掉视频", "before": f"{len(backs)} 个", "after": ""}], say, undo if any(backs) else None)


PLAY = {"properties": {
    "name": {"type": "string", "description": "视频名或其中几个字（下载的、录像、剪好的都找）"},
    "id": {"type": "string", "description": "页面上用的编号"},
    "kind": {"type": "string", "enum": ["dl", "rec", "cut"], "enumNames": ["下载的", "录像", "剪好的"]},
    "at": {"type": "number", "description": "从第几秒开始放，不写 = 接着上次看到的地方"}}}
page_command("video.play", "在视频页打开播放器放一个视频", page="videos", params=PLAY)
page_command("video.tab", "视频页换到哪一栏", page="videos", params={"properties": {
    "tab": {"type": "string", "enum": ["dl", "rec", "cut"], "enumNames": ["下载的视频", "助手的录像", "剪好的视频"]}},
    "required": ["tab"]})
page_command("video.open_series", "视频页点进一部剧，看它的各集", page="videos", params={"properties": {
    "name": {"type": "string", "description": "剧名；空字符串 = 回到全部视频"}}})
CONTROLS = {"play": "播放", "pause": "暂停", "seek": "跳到第 value 秒", "skip": "往后跳 value 秒（往回写负数）",
            "rate": "倍速改成 value", "volume": "音量改成 value（0–100）", "louder": "大声点", "quieter": "小声点",
            "mute": "静音", "unmute": "取消静音", "next": "下一集", "restart": "从头放", "full": "全屏",
            "exit_full": "退出全屏", "close": "关掉播放器"}
page_command("video.control", "管着视频页正在放的那个视频（暂停、快进、倍速、音量、下一集、全屏、关掉）", page="videos",
             stay="现在没有在放的视频：先用 video.play 打开一个", instant=True, params={"properties": {
                 "do": {"type": "string", "enum": list(CONTROLS), "enumNames": list(CONTROLS.values())},
                 "value": {"type": "number", "description": "秒数、倍速、音量"}}, "required": ["do"]})
page_command("video.clean", "打开「挑几个删」：最占地方、最久没看的排前面，用户自己勾", page="videos")
page_command("video.shots", "打开一个分析过的视频的分镜和文字稿", page="videos", params={"properties": {
    "name": {"type": "string", "description": "视频名"}, "id": VID}})
page_command("video.analyse", "视频页 ⋯ 里的「视频分析」：替用户跟助手说一句（助手自己做用 video_brief）", page="videos",
             agent=False, params={"properties": {"id": VID, "kind": PLAY["properties"]["kind"]}, "required": ["id"]})
page_command("video.autocut", "视频页 ⋯ 里的「自动剪辑」：替用户跟助手说一句（助手自己做用 video_edit）", page="videos",
             agent=False, params={"properties": {"id": VID, "kind": PLAY["properties"]["kind"]}, "required": ["id"]})


@command("video.cover", "把分析过的视频里的一张分镜图设为这个视频的封面", params={"properties": {
    "name": NAME, "shot": {"type": "integer", "description": "第几个分镜（卡片上写的数）"},
    "file": {"type": "string", "description": "分镜图的路径（页面上用的，助手写 name 和 shot）"}}})
def set_cover(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import videos
    file = a.get("file")
    if not file:
        folder = named(ctx, a.get("name")).parent
        try:
            shots = json.loads((folder / "brief.json").read_text(encoding="utf-8")).get("shots") or []
        except (OSError, ValueError, AttributeError) as e:
            raise ValueError("这个视频还没做过视频分析，没有分镜图可以当封面") from e
        own = {r.get("index"): r for r in shots if not r.get("repeat") and r.get("image")}
        if a.get("shot") not in own:
            raise ValueError(f"shot 写第几个分镜（一共 {len(own)} 个）")
        file = (folder / "shots" / Path(own[a["shot"]].get("frame") or own[a["shot"]]["image"]).name).resolve() \
            .relative_to((ctx.st.user_data / "videos").resolve()).as_posix()
    route(videos.set_cover, ctx.request, videos.FileBody(file=file))
    return Done([], "封面换好了")
