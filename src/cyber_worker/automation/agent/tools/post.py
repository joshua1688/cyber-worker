"""评论、发帖、朋友圈：助手定意思和配什么，写作模块（engine/voice/compose）按人格写成稿，
放进审核，聊天里给预览卡片，再用选项问你现在发、定时发还是先不发。不在这里发任何东西。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2

from cyber_worker.automation.media import captures, library, which_video
from cyber_worker.engine.planner.situation import Decision
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.engine.publish_road import asked
from cyber_worker.engine.review import instruction, when_of
from cyber_worker.engine.voice import occasions, platforms
from cyber_worker.engine.voice.compose import Brief, Composed, Media, Refused, missing

VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
MEDIA_MAX = 9      # 朋友圈最多九张图
LOOK_SIDE = 1024   # 给模型看的图缩到这么大
NOTE_MAX = 900     # 视频总结（整段的和分段的）给模型看多少字
FRAMES_MAX = 3     # 视频的分镜网格最多给模型看几张
_SHOT_NO = re.compile(r"(?:第\s*)?镜头\s*\d+")  # 分析时给镜头编的号，看视频的人不知道
LOOK_FIRST = "to_review 先没写，还没看过"


class PostError(Exception):
    """给模型看的原因：配的图找不到、评论的那条读不到。"""


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in captures.IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    raise PostError(f"{path.name} 不是图片也不是视频")


def summary_of(path: Path, root: Path | None = None) -> dict:
    """视频分析写的总结：和视频放一起，或者（不在视频库里的）在视频库里同名的文件夹。没分析过是空的。"""
    if got := library.load_json(path.parent, library.SUMMARY):
        return got
    if root is None:
        return {}
    folder = library.brief_dir(root, path)
    brief = library.load_json(folder, library.BRIEF) or {}
    same = brief.get("video") and Path(str(brief["video"])).resolve() == path.resolve()  # 同名的别的视频不算
    return (library.load_json(folder, library.SUMMARY) or {}) if same else {}


def _length(seconds: float) -> str:
    s = int(float(seconds))
    return f"{s // 60} 分 {s % 60} 秒" if s >= 60 else f"{s} 秒"


def video_note(path: Path, root: Path | None = None) -> str:
    """视频分析过的总结 + 时长：模型看不了视频，靠这段知道里面是什么。"""
    summary = summary_of(path, root)
    parts = []
    if seconds := seconds_of(path):
        parts.append(_length(seconds))
    edit = library.load_json(path.parent, "edit.json") or {}
    if (whole := edit.get("duration")) and (kept := edit.get("kept")) and float(whole) > float(kept) + 1:
        parts.append(f"是剪过的：原片 {_length(whole)}")
    if summary.get("overall"):
        each = "；".join(str(x.get("text") or "") for x in summary.get("parts") or [] if x.get("text"))
        said = str(summary["overall"]) + (f" 分段：{each}" if each else "")
        parts.append(_SHOT_NO.sub("前面的画面", said)[:NOTE_MAX])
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
        out.append(video_media(path, Path(rt.video_dir) if rt.video_dir else None) if kind == "video" else Media(kind, str(path)))
    return out


def video_media(path: Path, root: Path | None = None) -> Media:
    return Media("video", str(path), video_note(path, root), seconds_of(path), library.title_of(path),
                 bool(summary_of(path, root).get("overall")), frames_of(path, root))


def media_row(m: Media) -> dict:
    """审核条目里记的一项：剪好的视频带上配好的封面，发的时候一起传。"""
    covers = library.titled_covers(Path(m.path)) if m.kind == "video" else []
    return {"kind": m.kind, "path": m.path, **({"covers": covers} if covers else {})}


def frames_of(path: Path, root: Path | None = None) -> tuple[str, ...]:
    """视频分析拼的网格图，均匀挑几张。"""
    if not summary_of(path, root):
        return ()
    folder = path.parent if (path.parent / library.SUMMARY).exists() or root is None else library.brief_dir(root, path)
    every = [g for g in (library.load_json(folder, library.BRIEF) or {}).get("grids") or [] if Path(g).is_file()]
    if len(every) <= FRAMES_MAX:
        return tuple(every)
    return tuple(every[round(i * (len(every) - 1) / (FRAMES_MAX - 1))] for i in range(FRAMES_MAX))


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
               "recordings": lambda: recording_named(root, name),
               "edits": lambda: video_named(library.edits_root(root), name)}
    want = PLACES.get(place, place)
    hits = {k: v for k, find in finders.items() if (not want or k == want) and (v := find()) is not None}
    if len(hits) == 1:
        return next(iter(hits.values()))
    if not hits:
        raise PostError(f"视频页上没找到「{name}」，或者对上了好几个：写全名")
    both = "、".join(k for k, v in PLACES.items() if v in hits)
    raise PostError(f"「{name}」在{both}视频里都有：media 这一项加 from（{' / '.join(PLACES)}）说是哪一个")


def recording_named(root: Path, name: str) -> Path | None:
    """助手的录像里说的那一个；对上好几个就列出来，不替用户挑。"""
    every = [k for k in which_video.known(root) if k.kind == which_video.RECORDED]
    got = which_video.match(name, every)
    if got.several and got.why != "接近":
        raise PostError(which_video.ask_which(name, got.several))
    return got.one.path if got.one and got.why in ("一样", "包含") else None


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
    """给模型看的图：配的图片；视频用分镜网格，没分析过的用封面（封面常是第一帧，只有桌面和水印，有网格就不用它）。"""
    out = []
    for m in media:
        path = Path(m.path)
        shown = (path,) if m.kind != "video" else tuple(map(Path, m.frames)) or (library.cover_of(path),)
        out += [data for p in shown if p.is_file() and (data := _look(p))]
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


def options(platform: str, at: str = "", item_id: int = 0) -> list[dict]:
    """发还是不发；定时发不单列，走选项块自带的「其他」（打字说几点）。用户已经说了时间，第一项就是那个时间。
    item_id：待审队列里的第几条，选了「先不发」记到它上面。"""
    send = ({"title": f"{at} 再发", "detail": "到点我再发"} if at
            else {"title": "现在发", "detail": f"发到{platform}" if platform else "马上交给我去发"})
    keep = {"title": "先不发", "detail": "留在审核里，想发了再点", "put_off": item_id}
    return [{**send, "recommend": True}, keep]


def card(item_id: int, occasion: str, platform: str, got: Composed, media: list[Media], post: dict | None) -> dict:
    return {"kind": "post", "id": item_id, "occasion": occasion, "platform": platform, "text": got.text,
            "title": got.title, "tags": list(got.tags),
            "media": [{"kind": m.kind, "n": i} for i, m in enumerate(media)],
            "post": {k: v for k, v in (post or {}).items() if k != "pics"} | {"pics": len((post or {}).get("pics") or [])}
            if post else None}


@dataclass(frozen=True)
class Written:
    """写好、放进审核的一条。"""
    id: int
    platform: str
    app: str
    to: str
    got: Composed
    meta: dict
    place: occasions.Occasion


def handle(rt, c) -> None:
    """to_review 写的是评论 / 帖子 / 朋友圈。platforms 写了好几个：每个平台各写一版，放一起问一次。"""
    names = list(dict.fromkeys(str(p).strip() for p in c.args.get("platforms") or [] if str(p).strip()))
    if len(names) > 1:
        _several(rt, c, names)
        return
    a, run, st = {**c.args, "platform": names[0]} if names else c.args, c.run, c.task
    one = _write(rt, c, a)
    if one is None:
        return
    at, direct = str(a.get("at") or ""), bool(one.meta.get("direct"))
    if direct and at:
        when = str(one.meta["at"])
        c.end({"note": f"写好了，{when[5:7]} 月 {when[8:10]} 日 {when[11:16]} 发到{one.platform}。"
                       "想改、想先别发，在审核里都行。"})
        return
    if direct:  # 用户在聊天里直接让发的：不再问，这件事接着去发
        run.one_off = True
        run.ordered = {"platform": one.platform, "title": one.got.title, "text": one.got.text}
        item = ReviewItem(one.id, "", "assistant", one.app, one.to, one.got.text,
                          meta=json.dumps(one.meta, ensure_ascii=False))
        st.done.append(f"写好了，用户看得到内容。他直接说了要发，这就是确认，不用再问："
                       f"现在就去发，一字不改。{instruction(item, _device(rt), _installed(rt))}。"
                       "真发出去了再 finish，说一句发到哪了；没发成就 fail 说清卡在哪")
        return
    st.done.append(
        f"写好了{one.place.name}，放进了审核（第 {one.id} 条），预览卡片已经给用户看了，字和图用户能在卡片上改。"
        f"接着按用户的回答办：现在发 → app_do review.send {{\"id\": {one.id}}}；"
        f"说了时间 → review.send 带 at（几点几分或完整时间，说得含糊就再问）；"
        f"要改内容 → app_do review.edit {{\"id\": {one.id}, …}} 改这一条（别再 to_review 写新的），改好再问一次发不发；"
        f"先不发 → finish 说留在审核里了；不要了 → review.skip")
    c.redo = Decision("", "ask_user", {"question": f"这条{one.place.name}写好了，发吗？",
                                       "options": options(one.platform, at, one.id)})


def _several(rt, c, names: list[str]) -> None:
    """同一个内容发到好几个平台：逐个按平台的写法写，写完一起给用户看、问一次。写不成的说明原因，不耽误别的。"""
    batch, before = f"{c.run.id}-{len(c.run.cards)}", len(c.task.done)
    wrote: list[Written] = []
    for name in names:
        one = _write(rt, c, {**c.args, "platform": name, "direct": False}, batch)
        if c.result is not None:
            return
        if one is not None:
            wrote.append(one)
        elif len(c.task.done) > before and c.task.done[-1].startswith(LOOK_FIRST):
            return  # 先去看视频，看完再写全部
        else:
            c.task.done[-1] = f"{name}：{c.task.done[-1]}"
    if not wrote:
        return
    at = str(c.args.get("at") or "")
    rows = "、".join(f"{w.platform}（第 {w.id} 条）" for w in wrote)
    c.task.done.append(
        f"{len(wrote)} 个平台的都写好了，放进了审核：{rows}，预览卡片已经给用户看了，字和图用户能在卡片上改。"
        "接着按用户的回答办：要发的那几个，一条一条 app_do review.send 带 id"
        + (f"、at「{at}」" if at else "（说了时间就带 at）") + "；没说要发的不发，留在审核里；"
        "要改哪一条 → app_do review.edit 改那一条（别再 to_review 写新的），改好再问一次；都先不发 → finish 说都留在审核里了")
    items = [{"id": w.id, "platform": w.platform} for w in wrote]
    c.redo = Decision("", "ask_user", {
        "question": f"{len(wrote)} 个平台的都写好了，发吗？只发其中几个就说名字",
        "options": [{"title": f"{at} 全部发" if at else "全部发", "detail": "、".join(w.platform for w in wrote),
                     "recommend": True, "batch": items},
                    {"title": "先都不发", "detail": "留在审核里，想发了再点", "put_off": [w.id for w in wrote]}]})


_EXCEPT = re.compile(r"除了|除开|以外|之外|不发|别发|不要|先不|去掉")


def declined(options: list[dict], picked: int | None, reply: str) -> list[int]:
    """问「发吗」以后，用户没要发的是审核里的哪几条：选了「先不发」的；一批里只点了几个平台的名，剩下的。
    话里有「除了…」「…不发」的不猜，交给模型照意思办。"""
    if picked is not None:
        off = options[picked].get("put_off") or []
        return [int(i) for i in (off if isinstance(off, list) else [off])]
    batch: list[dict] = next((o["batch"] for o in options if isinstance(o, dict) and o.get("batch")), [])
    named = {p.name for p in platforms.named(reply)}
    if not batch or not named or _EXCEPT.search(reply):
        return []
    return [int(x["id"]) for x in batch if platforms.find(x["platform"]).name not in named]


def _write(rt, c, a: dict, batch: str = "") -> Written | None:
    """写一条、放进审核、聊天里给预览。没写成返回 None，原因写进「已做」（或者直接收尾）。"""
    run, st = c.run, c.task
    platform = str(a.get("platform") or a.get("app") or "")
    occasion = str(a.get("occasion"))
    if occasion in ("post", "moments"):  # 认得的平台按表定（发到朋友圈就是朋友圈），认不出照模型说的
        occasion = platforms.occasion_of(platform, occasion)
    place = occasions.of(occasion)
    opened = [x[3:] for x in st.done if x.startswith("打开 ") and "失败" not in x]
    app = platforms.find(platform).app or (opened[-1] if opened else platform)
    try:
        media = media_of(rt, list(a.get("media") or [])) if place.media else []
        post = post_of(rt, run, a.get("post") or {"who": a.get("to", ""), "text": a.get("said", "")}) \
            if occasion == "comment" else None
    except (PostError, ValueError, TypeError) as e:
        st.done.append(f"to_review 没成：{e}")
        return None
    gist = str(a.get("gist") or a.get("text") or "")
    brief = Brief(occasion, gist, platform, (post or {}).get("who", ""), (post or {}).get("text", ""), tuple(media))
    via = asked(" ".join([run.text, *run.said]), str(a["via"])) if a.get("via") else ""
    device = _device(rt)
    if lack := missing(brief, via, device):
        st.done.append(f"to_review 没成：{lack}" + ("" if "问用户" in lack else "。问用户要发哪个视频 / 哪张图，或者换个平台"))
        return None
    if (blind := _unwatched(rt, run, media)) is not None:
        st.done.append(f"{LOOK_FIRST}「{Path(blind.path).name}」：不知道里面有什么，写出来就是编的。"
                       f"先 video_brief（path 写 {blind.path}），分析完照里面真有的内容改好 gist 再 to_review")
        return None
    try:
        got = rt.compose(brief, looks(media)) if rt.compose else None
    except Refused as e:
        c.end({"note": f"{e}，这条不写了"})
        return None
    if got is None:
        text = str(a.get("text") or "").strip()
        wordless = occasion == "moments" and media  # 朋友圈可以只发图
        if not text and not wordless:
            st.done.append("to_review 没成：写不出来（模型没给出能用的），换个说法写 gist 再试，或者直接写 text")
            return None
        got = Composed(text, str(a.get("title") or ""), tuple(a.get("tags") or ()))
    root = Path(rt.capture_dir or "user_data/captures")
    meta = {"occasion": occasion, "platform": platform, "title": got.title, "tags": list(got.tags),
            "media": [media_row(m) for m in media]}
    if (audience := str(a.get("audience") or "").strip()) and occasion != "comment":
        meta["audience"] = audience
    if via and occasion != "comment":
        meta["via"] = via
    if batch:
        meta["batch"] = batch
    if post:
        meta["post"] = {**post, "pics": [str(root / p) for p in post["pics"]]}
    to = (post or {}).get("who") or "我"
    why = str(a.get("why") or "") if occasion == "comment" else f"你说：「{run.text}」"
    at = str(a.get("at") or "")
    direct = direct_order(run, a, platform, occasion)
    if direct:
        try:
            meta |= {"direct": run.id} | ({"at": when_of(at)} if at else {})
        except ValueError as e:
            st.done.append(f"to_review 没成：{e}。问用户几点发")
            return None
    item_id = rt._review(app=app, to=to, draft=got.text, said=(post or {}).get("text", ""), why=why,
                         workflow=str(a.get("workflow", "")), meta=meta)
    with rt._lock:
        shown = card(item_id, occasion, platform, got, media, post)
        run.cards.append(shown | {"audience": meta.get("audience", ""), "direct": direct})
    return Written(item_id, platform, app, to, got, meta, place)


def _unwatched(rt, run, media: list[Media]) -> Media | None:
    """配的视频还没分析过：写之前先看。一个视频只提一次（分析不成、没接总结的照样能写，只写名字和时长里有的）。"""
    if not getattr(rt, "summarize", None):
        return None
    told = run.watch_told
    one = next((m for m in media if m.kind == "video" and not m.seen and m.path not in told), None)
    if one is not None:
        told.add(one.path)
    return one


def _device(rt) -> str:
    """电脑上接着的手机 / 平板的叫法，没接是空的。"""
    find = getattr(rt, "publish_device", None)
    return find() if find else ""


def _installed(rt):
    """那台设备上装了哪些包，不知道是 None。"""
    find = getattr(rt, "publish_packages", None)
    return find() if find else None


def direct_order(run, a: dict, platform: str, occasion: str) -> bool:
    """这条是用户在聊天里直接让发到这个平台的：写好就发。模型说是（direct）、原话也对得上才算；定时任务、评论不算。"""
    if not a.get("direct") or occasion not in ("post", "moments") or run.unattended:
        return False
    return platforms.ordered(" ".join([run.text, *run.said]), platform)


def preview_path(meta: dict, of: str, n: int) -> Path | None:
    """审核页、聊天卡片要显示的第 n 张：配的图 / 视频（media）、那段视频的封面（cover），或者评论的那条的配图（post）。
    只给条目里记着的文件。"""
    items = meta.get("media") if of in ("media", "cover") else (meta.get("post") or {}).get("pics")
    if not isinstance(items, list) or not 0 <= n < len(items):
        return None
    path = Path(items[n]["path"] if isinstance(items[n], dict) else items[n])
    if of == "cover":
        own = path.with_suffix(".jpg")  # 录像的封面和它同名
        path = own if own.is_file() else library.cover_of(path)
    return path if path.is_file() else None

