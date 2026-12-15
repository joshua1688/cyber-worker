"""评论、发帖、朋友圈：助手定意思和配什么，写作模块（engine/voice/compose）按人格写成稿，
放进审核，聊天里给预览卡片，再用选项问你现在发、定时发还是先不发。不在这里发任何东西。
"""

from __future__ import annotations

from pathlib import Path

import cv2

from cyber_worker.engine.planner.situation import Decision
from cyber_worker.engine.voice import occasions, platforms
from cyber_worker.engine.voice.compose import Brief, Composed, Media, Refused, missing
from cyber_worker.flow.agent.tools.media import recording_named
from cyber_worker.flow.media import captures, library

VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
MEDIA_MAX = 9      # 朋友圈最多九张图
LOOK_SIDE = 1024   # 给模型看的图缩到这么大
NOTE_MAX = 300     # 视频总结给模型看多少字


class PostError(Exception):
    """给模型看的原因：配的图找不到、评论的那条读不到。"""


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in captures.IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    raise PostError(f"{path.name} 不是图片也不是视频")


def _video_note(path: Path) -> str:
    """视频分析过的总结 + 时长：模型看不了视频，靠这句知道里面是什么。"""
    summary = library.load_json(path.parent, library.SUMMARY) or {}
    parts = []
    if seconds := seconds_of(path):
        s = int(seconds)
        parts.append(f"{s // 60} 分 {s % 60} 秒" if s >= 60 else f"{s} 秒")
    if summary.get("overall"):
        parts.append(str(summary["overall"])[:NOTE_MAX])
    return "，".join(parts)


def seconds_of(path: Path) -> float:
    """视频多长：下载时记在 info.json，剪好的记在 edit.json（剪完留下的长度）；都没有 = 0（不知道）。"""
    info = library.load_json(path.parent, library.info_of(path).name) or {}
    edit = library.load_json(path.parent, "edit.json") or {}
    try:
        return float(info.get("seconds") or edit.get("kept") or 0)
    except (TypeError, ValueError):
        return 0.0


def media_of(rt, refs: list) -> list[Media]:
    """{capture} 图片库里的图、{file} 本机的图或视频、{video} 视频页上的视频（按名字，下载的、助手的录像、剪好的都找）。"""
    root = Path(rt.capture_dir or "user_data/captures")
    out: list[Media] = []
    for ref in refs[:MEDIA_MAX]:
        if not isinstance(ref, dict):
            raise PostError("media 每项写 {capture}、{file} 或 {video}")
        if "capture" in ref:
            try:
                path = captures.resolve(root, str(ref["capture"]))
            except captures.CaptureError as e:
                raise PostError(str(e)) from e
        elif "video" in ref:
            path = video_of(rt, str(ref["video"]), str(ref.get("from") or ""))
        else:
            path = Path(str(ref.get("file") or "")).expanduser()
            if not path.is_file():
                raise PostError(f"找不到这个文件：{path}")
        kind = kind_of(path)
        out.append(Media(kind, str(path), _video_note(path), seconds_of(path)) if kind == "video" else Media(kind, str(path)))
    return out


PLACES = {"下载的": "downloads", "助手的录像": "recordings", "剪好的": "edits"}  # 视频页上的三栏


def video_of(rt, name: str, place: str = "") -> Path:
    """视频页上叫这个名字的视频。三栏都找；只在一栏对上就是它，几栏都有就要 from 说是哪一栏。"""
    path = Path(name).expanduser()
    if path.is_file():
        return path
    if rt.video_dir is None:
        raise PostError(f"找不到「{name}」")
    root = Path(rt.video_dir)
    finders = {"downloads": lambda: video_named(root, name),
               "recordings": lambda: recording_named(root.parent / "recordings", name),
               "edits": lambda: video_named(library.edits_root(root), name)}
    want = PLACES.get(place, place)
    hits = {k: v for k, find in finders.items() if (not want or k == want) and (v := find()) is not None}
    if len(hits) == 1:
        return next(iter(hits.values()))
    if not hits:
        raise PostError(f"视频页上没找到「{name}」，或者对上了好几个：写全名")
    both = "、".join(k for k, v in PLACES.items() if v in hits)
    raise PostError(f"「{name}」在{both}视频里都有：media 这一项加 from（{' / '.join(PLACES)}）说是哪一个")


def video_named(root: Path, name: str) -> Path | None:
    """按名字找一个文件夹里的视频：全名、开头对上，或者名字中间这一段正好只对上一个。"""
    if (hit := library.by_name(root, name)) is not None:
        return hit
    want = library.loose(name)
    hits = [v for v in library.videos(root) if want and want in library.loose(v.stem)]
    return hits[0] if len(hits) == 1 else None


def _look(path: Path) -> bytes | None:
    img = cv2.imread(str(path))
    if img is None:
        return None
    h, w = img.shape[:2]
    if max(h, w) > LOOK_SIDE:
        f = LOOK_SIDE / max(h, w)
        img = cv2.resize(img, (round(w * f), round(h * f)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else None


def looks(media: list[Media]) -> tuple[bytes, ...]:
    """给模型看的图：配的图片；视频用它的封面。"""
    out = []
    for m in media:
        path = Path(m.path)
        if m.kind == "video":
            path = library.cover_of(path)
        if path.is_file() and (data := _look(path)):
            out.append(data)
    return tuple(out)


def post_of(rt, run, ref) -> dict:
    """要评论的那条：{read: N} = 刚截长图读到的第 N 条；或者直接写 who / text / time / images。"""
    if not isinstance(ref, dict):
        raise PostError("评论要写 post：评论的是哪条（谁发的、写了什么）")
    if "read" in ref:
        feed = list(getattr(run, "feed", []) or [])
        n = int(ref["read"])
        if not 1 <= n <= len(feed):
            raise PostError(f"刚读到的只有 {len(feed)} 条，没有第 {n} 条")
        f = feed[n - 1]
        return {"who": f.get("who", ""), "text": f.get("text", ""), "time": f.get("time", ""), "pics": list(f.get("pics") or [])}
    root = Path(rt.capture_dir or "user_data/captures")
    pics = []
    for rel in ref.get("images") or []:
        try:
            captures.resolve(root, str(rel.get("capture") if isinstance(rel, dict) else rel))
            pics.append(str(rel.get("capture") if isinstance(rel, dict) else rel))
        except captures.CaptureError:
            continue
    if not str(ref.get("text") or "").strip() and not pics:
        raise PostError("评论的那条写了什么（post.text）没给")
    return {"who": str(ref.get("who") or ""), "text": str(ref.get("text") or ""), "time": str(ref.get("time") or ""),
            "pics": pics}


def options(platform: str, at: str = "") -> list[dict]:
    """发还是不发；定时发不单列，走选项块自带的「其他」（打字说几点）。用户已经说了时间，第一项就是那个时间。"""
    send = ({"title": f"{at} 再发", "detail": "到点我再发"} if at
            else {"title": "现在发", "detail": f"发到{platform}" if platform else "马上交给我去发"})
    keep = {"title": "先不发", "detail": "留在审核里，想发了再点"}
    return [{**send, "recommend": True}, keep]


def card(item_id: int, occasion: str, platform: str, got: Composed, media: list[Media], post: dict | None) -> dict:
    return {"kind": "post", "id": item_id, "occasion": occasion, "platform": platform, "text": got.text,
            "title": got.title, "tags": list(got.tags),
            "media": [{"kind": m.kind, "n": i} for i, m in enumerate(media)],
            "post": {k: v for k, v in (post or {}).items() if k != "pics"} | {"pics": len((post or {}).get("pics") or [])}
            if post else None}


def handle(rt, c) -> None:
    """to_review 写的是评论 / 帖子 / 朋友圈。"""
    run, a, st = c.run, c.args, c.task
    platform = str(a.get("platform") or a.get("app") or "")
    occasion = str(a.get("occasion"))
    if occasion in ("post", "moments"):  # 认得的平台按表定（发到朋友圈就是朋友圈），认不出照模型说的
        occasion = platforms.occasion_of(platform, occasion)
    place = occasions.of(occasion)
    opened = [x[3:] for x in st.done if x.startswith("打开 ") and "失败" not in x]
    app = opened[-1] if opened else platform
    try:
        media = media_of(rt, list(a.get("media") or [])) if place.media else []
        post = post_of(rt, run, a.get("post") or {"who": a.get("to", ""), "text": a.get("said", "")}) \
            if occasion == "comment" else None
    except (PostError, ValueError, TypeError) as e:
        st.done.append(f"to_review 没成：{e}")
        return
    gist = str(a.get("gist") or a.get("text") or "")
    brief = Brief(occasion, gist, platform, (post or {}).get("who", ""), (post or {}).get("text", ""), tuple(media))
    if lack := missing(brief):
        st.done.append(f"to_review 没成：{lack}" + ("" if "问用户" in lack else "。问用户要发哪个视频 / 哪张图，或者换个平台"))
        return
    try:
        got = rt.compose(brief, looks(media)) if rt.compose else None
    except Refused as e:
        c.end({"note": f"{e}，这条不写了"})
        return
    if got is None:
        text = str(a.get("text") or "").strip()
        if not text and not media:
            st.done.append("to_review 没成：写不出来（模型没给出能用的），换个说法写 gist 再试，或者直接写 text")
            return
        got = Composed(text, str(a.get("title") or ""), tuple(a.get("tags") or ()))
    root = Path(rt.capture_dir or "user_data/captures")
    meta = {"occasion": occasion, "platform": platform, "title": got.title, "tags": list(got.tags),
            "media": [{"kind": m.kind, "path": m.path} for m in media]}
    if (audience := str(a.get("audience") or "").strip()) and occasion != "comment":
        meta["audience"] = audience
    if post:
        meta["post"] = {**post, "pics": [str(root / p) for p in post["pics"]]}
    to = (post or {}).get("who") or "我"
    why = str(a.get("why") or "") if occasion == "comment" else f"你说：「{run.text}」"
    item_id = rt._review(app=app, to=to, draft=got.text, said=(post or {}).get("text", ""), why=why,
                         flow=str(a.get("flow", "")), meta=meta)
    with rt._lock:
        run.cards.append(card(item_id, occasion, platform, got, media, post) | {"audience": meta.get("audience", "")})
    at = str(a.get("at") or "")
    st.done.append(
        f"写好了{place.name}，放进了审核（第 {item_id} 条），预览卡片已经给用户看了，字和图用户能在卡片上改。"
        f"接着按用户的回答办：现在发 → app_do review.send {{\"id\": {item_id}}}；"
        f"说了时间 → review.send 带 at（几点几分或完整时间，说得含糊就再问）；"
        f"先不发 → finish 说留在审核里了；不要了 → review.skip")
    c.redo = Decision("", "ask_user", {"question": f"这条{place.name}写好了，发吗？", "options": options(platform, at)})


def preview_path(meta: dict, of: str, n: int) -> Path | None:
    """审核页、聊天卡片要显示的第 n 张：配的图 / 视频（media），或者评论的那条的配图（post）。只给条目里记着的文件。"""
    items = meta.get("media") if of == "media" else (meta.get("post") or {}).get("pics")
    if not isinstance(items, list) or not 0 <= n < len(items):
        return None
    path = Path(items[n]["path"] if isinstance(items[n], dict) else items[n])
    return path if path.is_file() else None

