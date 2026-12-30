"""分享窗口（视频页、人格页共用）：给选中的平台写文案；点「去发布」就交给助手去那个平台填好，等你点发布。

助手自己不用这两条：你在聊天里直接说「发到抖音」走 to_review（写好直接发）。
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from cyber_worker.automation import run_trace
from cyber_worker.engine.publish_road import on_phone
from cyber_worker.engine.voice import platforms
from cyber_worker.engine.voice.compose import Brief, Media, missing, tags_of
from cyber_worker.studio.commands import Done, command, route

NOTE_MAX = 500  # 录像那次的结果给写作模块看多少字

SOURCE = {"type": "object",
          "description": "分享哪个：kind = rec 助手的录像 / cut 剪好的视频 / dl 下载的视频 / image 图片库里的图，id 是它的编号",
          "properties": {"kind": {"type": "string", "enum": ["rec", "cut", "dl", "image"]}, "id": {"type": "string"},
                         "about": {"type": "string", "description": "图片说的是什么"},
                         "more": {"type": "array", "items": {"type": "string"}, "description": "一起发的另外几张图的编号"},
                         "keys": {"type": "array", "items": {"type": "string"}, "description": "聊天截图里是哪几块聊天"}},
          "required": ["kind", "id"]}


def media_of(ctx, source: dict) -> tuple[Media, str]:
    """要分享的文件，和写文案时知道的：叫什么、讲了什么。"""
    from cyber_worker.automation.agent.tools.post import video_media
    from cyber_worker.automation.media import captures
    from cyber_worker.studio.routes import edited_videos, recordings, videos
    kind, given = source.get("kind"), str(source.get("id") or "")
    if kind == "image":
        try:
            path = captures.resolve(Path(ctx.st.user_data) / "captures", given)
        except captures.CaptureError as e:
            raise ValueError(str(e)) from e
        return Media("image", str(path)), str(source.get("about") or "分享这张图")
    if kind == "cut":
        path = edited_videos.video_in(route(edited_videos.folder_of, ctx.request, given))
        return video_media(path), f"分享这个视频：{path.stem}"
    if kind == "dl":
        path = route(videos.resolve, ctx.request, given)
        return video_media(path), f"转发这个视频：{path.stem}"
    path = route(recordings.resolve, ctx.request, given)
    meta = _json(path.with_suffix(".json"))
    trace = _json(path.with_suffix(run_trace.TRACE))
    did = trace.get("objective") or meta.get("title") or meta.get("game") or path.stem
    about = f"分享这段电脑自动操作的录像，它做的事：{did}"
    if trace.get("status") == "done" and trace.get("answer"):
        about += f"。最后的结果：{str(trace['answer'])[:NOTE_MAX]}"
    return Media("video", str(path), seconds=float(meta.get("seconds") or 0)), about


def _json(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _device(ctx) -> str:
    find = getattr(ctx.st.live, "publish_device", None)
    return find() if find else ""


def _installed(ctx):
    find = getattr(ctx.st.live, "publish_packages", None)
    return find() if find else None


def _brief(ctx, a: dict) -> tuple[Brief, platforms.Platform]:
    name = str(a.get("platform") or "")
    if not platforms.known(platforms.find(name)):
        raise ValueError("先选发到哪个平台")
    media, about = media_of(ctx, a.get("source") or {})
    where = platforms.form(name, [media.kind])  # 发图和发视频规矩不一样的，按这次发的取
    kind = (a.get("source") or {}).get("kind")
    rest = ((a.get("source") or {}).get("more") or []) if kind == "image" else []
    more = [media_of(ctx, {"kind": "image", "id": x})[0] for x in rest]
    brief = Brief(where.occasion, about, where.name, media=(media, *more),
                  about_ai=kind not in ("cut", "dl"), reposted=kind == "dl")
    if lack := missing(brief, device=_device(ctx)):
        raise ValueError(lack.split("问用户")[0])
    return brief, where


@command("share.write", "分享窗口：给这个平台写一版文案", agent=False, params={"properties": {
    "platform": {"type": "string", "description": "发到哪个平台"}, "source": SOURCE,
    "past": {"type": "array", "items": {"type": "string"},
             "description": "换一版：以前写过的几版，早的在前"}}, "required": ["platform", "source"]})
def write(ctx, a: dict) -> Done:
    from cyber_worker.automation.agent.tools.post import looks
    from cyber_worker.studio.commands.chat_export import words_of
    brief, _where = _brief(ctx, a)
    keys = [str(k) for k in (a.get("source") or {}).get("keys") or []]
    past = tuple(str(t) for t in a.get("past") or [] if str(t).strip())
    brief = replace(brief, past=past, transcript=words_of(ctx, keys, len(past)) if keys else "")
    compose = getattr(ctx.st.live, "compose", None)
    got = compose(brief, _pictures(looks, brief)) if compose else None
    if got is None:
        raise ValueError("这次没写出来：点「换一版」再试，或者自己写")
    return Done([], "", data={"text": got.text, "title": got.title, "tags": list(got.tags)})


def _pictures(looks, brief: Brief) -> tuple[bytes, ...]:
    """给模型看的画面：图片自己，视频用封面（录像的封面和它同名）。"""
    m = brief.media[0]
    own = Path(m.path).with_suffix(".jpg")
    return looks([Media("image", str(own))] if m.kind == "video" and own.is_file() else [m])


@command("share.publish", "分享窗口：交给助手去这个平台上传、填好文案，等你点发布", agent=False, risk="send", params={
    "properties": {
        "platform": {"type": "string", "description": "发到哪个平台"}, "source": SOURCE,
        "text": {"type": "string", "description": "正文"}, "title": {"type": "string", "description": "标题"},
        "tags": {"type": "array", "items": {"type": "string"}, "description": "话题"},
        "audience": {"type": "string", "description": "谁可以看：这个平台能选的那几样"}},
    "required": ["platform", "source"]})
def publish(ctx, a: dict) -> Done:
    from cyber_worker.automation.agent.tools.post import media_row
    review = getattr(ctx.st, "review", None)
    if review is None:
        raise ValueError("这里没有接审核，发不了")
    brief, where = _brief(ctx, a)
    text, title = str(a.get("text") or "").strip(), str(a.get("title") or "").strip()
    if where.title and not title:
        raise ValueError(f"{where.name}要有标题")
    if len(text) > where.max_chars:
        raise ValueError(f"正文 {len(text)} 字，{where.name}最多 {where.max_chars} 字")
    if len(title) > where.title_max:
        raise ValueError(f"标题 {len(title)} 字，{where.name}最多 {where.title_max} 字")
    audience = str(a.get("audience") or "").strip()
    if audience and audience not in where.audiences:
        can = f"，能选：{'、'.join(where.audiences)}" if where.audiences else ""
        raise ValueError(f"{where.name}不能选「{audience}」{can}")
    busy = ctx.st.live.busy()
    meta = {"occasion": where.occasion, "platform": where.name, "title": title if where.title else "",
            "tags": list(tags_of(a.get("tags") or [])) if where.tags else [],
            "media": [media_row(m) for m in brief.media], "confirm": True}
    if audience:
        meta["audience"] = audience
    item_id = review.add(app=where.app or where.name, to="我", draft=text, why="你点了分享", meta=meta)
    name = platforms.SHORT.get(where.name, where.name)
    by = "用手机" if on_phone(where, "", _device(ctx), _installed(ctx)) else ""
    return Done([], f"助手忙完手上的就{by}去{name}" if busy else f"{by}去{name}了，填好叫你点发布", data={"id": item_id})


@command("share.send", "分享窗口：交给助手发给微信、QQ 上的一个人或一个群", agent=False, risk="send", params={"properties": {
    "app": {"type": "string", "description": "微信 / QQ"}, "to": {"type": "string", "description": "名字或群名"},
    "text": {"type": "string", "description": "图后面跟着说的一句"}, "source": SOURCE}, "required": ["app", "to", "source"]})
def send(ctx, a: dict) -> Done:
    app, to, text = (" ".join(str(a.get(k) or "").split()) for k in ("app", "to", "text"))
    if not to:
        raise ValueError("先写发给谁")
    source = a.get("source") or {}
    ids = [str(source.get("id") or ""), *(source.get("more") or [])] if source.get("kind") == "image" else []
    medias = [media_of(ctx, {"kind": "image", "id": x})[0] for x in ids] or [media_of(ctx, source)[0]]
    what = "这张图" if len(ids) == 1 else f"这 {len(ids)} 张图" if ids else "这个视频"
    refs = [f"附图：截图编号 {x}" for x in ids] or [f"附件：{medias[0].path}"]
    say = f"把{what}发给{app}上的「{to}」" + (f"，再跟一句「{text}」" if text else "") + f"（{'，'.join(refs)}）"
    live = ctx.st.live
    live.say(say, live.persona, "")
    return Done([], f"交给助手去{app}发了")
