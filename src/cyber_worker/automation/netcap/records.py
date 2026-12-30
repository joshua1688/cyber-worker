"""从接口返回的 JSON 里认出一条条（接口记录抽取，和 automation/feed 认网页记录同一个思路，对象换成 JSON）。

1. 找「同一种对象排成的列表」（数组里是对象，字段大多相同）。
2. 每个对象按字段名和值的样子认出：谁、头像、正文、标题、时间、赞、回复数、上级、链接、封面、价格、时长。
3. 整个列表按多数对象的样子定内容类型（评论 / 动态 / 视频 / 商品 / 用户 / 消息 / 文章）。
4. 对象里再嵌着的同类列表（楼中楼）是它的下级，parent 指向它。
各网站的字段名不同，这里只认通用的说法；认不出的列表不出条目。"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from datetime import UTC, datetime

from cyber_worker.automation.feed import when
from cyber_worker.automation.netcap import html_tree

CONTENT_KINDS = {"comment": "评论", "post": "动态", "video": "视频", "product": "商品", "user": "用户",
                 "message": "消息", "article": "文章"}
DEPTH = 4          # 一个对象往里看几层
WALK_DEPTH = 24    # 整个 JSON（网页转成的树更深）往里找列表最多几层
ITEMS_MAX = 2000   # 一个响应最多认出这么多条
SHARE = 0.6        # 列表里这么多对象像一条内容，才算一个内容列表
WHO_MAX = 40
TAG = re.compile(r"<[^>]+>")
JSONP = re.compile(r"^\s*[\w$.]+\s*\(\s*(.*)\s*\)\s*;?\s*$", re.S)

_ID = {"id", "id_str", "pid", "rpid", "rpid_str", "comment_id", "cid", "note_id", "aweme_id", "bvid", "aid", "item_id",
       "post_id", "status_id", "msg_id", "message_id", "mid_str", "uuid", "thingid", "comment_id_str"}
# 常写着「所属的东西」的 id（评论里的 note_id、item_id 是笔记 / 文章的）：同一层有自己的 id 时让给它
_ID_OWNER = {"note_id", "aweme_id", "bvid", "aid", "item_id", "post_id", "mid_str"}
_PARENT = {"parent", "parent_id", "parent_str", "root", "root_id", "root_str", "reply_to", "reply_id", "reply_to_id",
           "in_reply_to_status_id", "in_reply_to_id", "parent_comment_id", "reply_comment_id", "target_comment_id",
           "parentid"}
_WHO = {"uname", "nickname", "nick", "nick_name", "screen_name", "username", "user_name", "display_name", "login",
        "author_name", "name", "author", "sender_name", "from_name", "user"}
_NAME_TAIL = ("uname", "nickname", "username", "screenname", "displayname", "_nick")  # puname、author_nickname、user_nick
_USERISH = ("user", "member", "author", "owner", "up", "sender", "from", "creator", "uploader", "poster", "account")
_AVATAR = {"avatar", "face", "avatar_url", "profile_image_url", "profile_image_url_https", "head", "headimg",
           "head_url", "avatar_thumb", "avatar_larger", "avatar_medium", "photo", "image", "icon", "portrait",
           "avatar_hd", "pfp"}
_TEXT = {"message", "content", "text", "body", "desc", "description", "comment", "summary", "excerpt", "full_text",
         "raw_text", "selftext", "msg", "intro", "abstract", "brief", "caption"}
_WHO_REF = {"author_id", "user_id", "uid", "owner_id", "creator_id", "sender_id", "from_id", "from_uid",
            "poster_id", "member_id", "account_id", "author_uid"}
_SHOWN_NAME = ("name_show", "display_name", "screen_name", "nickname", "nick", "nick_name", "uname", "user_name", "username",
               "name", "login")
_TEXT_TAIL = {"content", "text", "message", "msg", "body"}
_TITLE = {"title", "subject", "headline", "name", "goods_name", "item_name", "product_name"}
_TIME = ("time", "date", "created", "ctime", "pubdate", "published", "timestamp", "pub_ts", "updated", "mtime")
_LIKES = {"agree_num", "praise_num", "zan_num", "upvotes", "ups",
          "like", "likes", "like_count", "digg_count", "liked_count", "favorite_count", "vote_count", "voteup_count",
          "score", "attitudes_count", "thumbs_up", "likecount", "praise_count", "like_num"}
_REPLIES = {"rcount", "reply_count", "replies_count", "comment_count", "comments_count", "sub_comment_count",
            "child_comment_count", "reply_comment_total", "total_number", "num_comments", "descendants", "replies_num",
            "reply_num", "commentcount"}
_PRICE = {"price", "sale_price", "current_price", "final_price", "min_price", "jd_price", "promotion_price"}
_DURATION = {"duration", "video_duration", "length", "duration_ms", "play_time"}
_URL = {"url", "link", "href", "share_url", "jump_url", "uri", "permalink", "web_url", "short_link", "arcurl"}
_IMAGE = {"cover", "pic", "thumbnail", "thumb", "img", "cover_url", "poster", "pic_url", "first_frame", "thumbnail_url",
          "image_url", "images", "pics", "pictures", "image_list", "thumbnails"}
_WRAP = {"simpletext", "runs", "thumbnails"}  # 值外面包的一层（authorName.simpleText、message.runs）：按外层字段名认
_PHOTO_TAIL = ("photo", "avatar", "image", "icon", "pic")
_VIDEOISH = ("video", "aweme", "bvid", "play", "vod")


def parse_json(body: bytes) -> object | None:
    """JSON（也认 JSONP 包着的）；不是就是 None。"""
    text = body.decode("utf-8", "replace").strip()
    if not text or (text[0] not in "{[" and not JSONP.match(text[:200] + text[-10:])):
        return None
    for t in (text, (m.group(1) if (m := JSONP.match(text)) else "")):
        if not t:
            continue
        try:
            return json.loads(t)
        except ValueError:
            continue
    return None


EMBED = re.compile(r"<script[^>]*type=[\"']application/(?:ld\+)?json[\"'][^>]*>(.*?)</script>"
                   r"|(?:window\.)?(__\w+__|__INITIAL_STATE__|__NEXT_DATA__|__NUXT__|_ssrData|SSR_RENDER_DATA)\s*=\s*",
                   re.S | re.I)


def embedded(page: str) -> list[object]:
    """网页里直接写着的数据：<script type="application/json">、window.__INITIAL_STATE__ = {…} 这类（服务器先渲染的网站，
    评论、视频列表常在这里，不再走接口）。"""
    out: list[object] = []
    dec = json.JSONDecoder()
    for m in EMBED.finditer(page):
        if m.group(1) is not None:
            try:
                out.append(json.loads(html.unescape(m.group(1)).strip()))
            except ValueError:
                pass
            continue
        at = m.end()
        try:
            obj, _ = dec.raw_decode(page, at)
            out.append(obj)
        except ValueError:
            continue
    return out


def items_of(body: bytes, now: datetime | None = None, page: bool = False, url: str = "") -> tuple[str, list[dict]]:
    """(内容类型, 一条条)：内容类型取认出最多的那种；认不出是 ("", [])。`page` = 正文是网页，找网页里写着的数据。
    `url` = 请求地址：列表在 $.data 这种没意思的路径下时，接口路径（comment/list）说明它是什么。"""
    if page:
        roots = embedded(body.decode("utf-8", "replace"))
    else:
        data = parse_json(body)
        roots = [] if data is None else [data]
    out: list[dict] = []
    for i, data in enumerate(roots):
        _walk(data, "$" if not page else f"$page[{i}]", out, None, 0, now or datetime.now())
    if (page or not roots) and html_tree.looks_html(body):  # 数据直接写在 HTML 里（没有接口的网站、网页片段）
        found: list[dict] = []
        _walk(html_tree.tree(body.decode("utf-8", "replace")), "$html", found, None, 0, now or datetime.now())
        seen = {(it.get("who"), str(it.get("text"))[:30]) for it in out}
        out += [it for it in found if (it.get("who") or it.get("at")) and (it.get("text") or it.get("title"))
                and (it.get("who"), str(it.get("text"))[:30]) not in seen]  # 导航、菜单没有作者和时间：不算一条
    if not out:
        return "", []
    out = _side_loaded(out, roots)
    out = _merge_same(out)
    if hint := _url_kind(url):
        for it in out:
            if it["kind"] == "post":
                it["kind"] = hint
    counts: dict[str, int] = {}
    for it in out:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
    return max(counts, key=lambda k: counts[k]), out[:ITEMS_MAX]


def _people(node, found: dict[str, tuple[str, str]], depth: int = 0) -> None:
    """数据里的人：有 id、有名字、没正文的对象（user_list、includes.users 这类表）→ {id: (名字, 头像)}。"""
    if depth > WALK_DEPTH:
        return
    if isinstance(node, list):
        for x in node[:500]:
            _people(x, found, depth + 1)
        return
    if not isinstance(node, dict):
        return
    pid = next((node[k] for k in ("id", "uid", "user_id", "id_str", "mid") if isinstance(node.get(k), (str, int))
                and not isinstance(node.get(k), bool)), None)
    name = next((node[k] for k in _SHOWN_NAME if isinstance(node.get(k), str) and 0 < len(node[k].strip()) <= WHO_MAX),
                None)
    if pid is not None and name and not any(isinstance(node.get(k), str) and len(node[k]) > 60 for k in _TEXT):
        avatar = next((_abs(node[k]) for k in _AVATAR if isinstance(node.get(k), str) and _is_url(node[k])), "")
        found.setdefault(str(pid), (name.strip(), avatar))
    for v in node.values():
        if isinstance(v, (list, dict)):
            _people(v, found, depth + 1)


def _side_loaded(items: list[dict], roots: list) -> list[dict]:
    """只写了作者 id 的条：到同一份数据里的人表里找名字（规范化的接口常这样写：贴吧 user_list、
    Twitter includes.users）。用上了的人表本身不算一条条内容。"""
    refs = [it for it in items if it.get("_who_ref") and not it.get("who")]
    if not refs:
        return [{k: v for k, v in it.items() if k != "_who_ref"} for it in items]
    people: dict[str, tuple[str, str]] = {}
    for r in roots:
        _people(r, people)
    used = set()
    for it in refs:
        if (hit := people.get(it["_who_ref"])) is not None:
            it["who"] = hit[0]
            if hit[1] and not it.get("avatar"):
                it["avatar"] = hit[1]
            used.add(it["_who_ref"])
    tables = {it["path"] for it in items if it.get("id") in used and it.get("path")} if used else set()
    kept = [{k: v for k, v in it.items() if k != "_who_ref"} for it in items if it.get("path") not in tables]
    for path in {it.get("path") for it in refs if it.get("who")}:  # 补上名字后重新看是什么（「谁说了什么」是动态 / 评论）
        group = [it for it in kept if it.get("path") == path]
        if group:
            kind = _kind_of(group, str(path))
            for it in group:
                it["kind"] = kind
    return kept


def items_in(data: object, now: datetime | None = None, single: bool = False) -> list[dict]:
    """已经解析好的数据里按字段名认出的一条条。`single` = 整个对象本身可能就是一条（流里一条消息一条记录）。"""
    out: list[dict] = []
    t = now or datetime.now()
    _walk(data, "$", out, None, 0, t)
    if not out and single and isinstance(data, dict):
        _walk([data], "$", out, None, 0, t)
    return out


def _walk(node, path: str, out: list[dict], parent: str | None, depth: int, now: datetime) -> None:
    if depth > WALK_DEPTH or len(out) >= ITEMS_MAX:
        return
    if isinstance(node, dict):
        for k, v in node.items():
            _walk(v, f"{path}.{k}", out, parent, depth + 1, now)
        return
    if not isinstance(node, list) or not node:
        return
    objs = [x for x in node if isinstance(x, dict)]
    if not objs:
        return
    fields = _own_ids([_fields(o, now) for o in objs])
    good = [f for f in fields if _meaningful(f)]
    if len(good) < max(1, SHARE * len(objs)):
        for i, o in enumerate(objs[:200]):
            _walk(o, f"{path}[{i}]", out, parent, depth + 1, now)
        return
    kind = _kind_of(good, path)
    _by_depth(fields)
    for o, f in zip(objs, fields, strict=True):
        if _meaningful(f):
            f["_src"] = sources(o, f, now)
    for i, (o, f) in enumerate(zip(objs, fields, strict=True)):
        if not _meaningful(f):
            continue
        key = f.get("id") or f"{path}[{i}]"
        item = {"kind": kind, "path": path, **{k: v for k, v in f.items() if k not in _SCRATCH}, "id": str(key)}
        if parent is not None and not item.get("parent"):
            item["parent"] = parent
        if item.get("parent") == item["id"]:  # 上级是自己（mid / root 写的是自己）：没有上级
            item.pop("parent")
        out.append(item)
        for k, v in o.items():  # 嵌着的列表（楼中楼、配图以外的）：下级
            if isinstance(v, (list, dict)):
                _walk(v, f"{path}[{i}].{k}", out, str(key), depth + 1, now)


SOURCED = ("who", "text", "title", "at", "id", "parent", "avatar", "likes", "replies")


def value_of(field: str, v: object, now: datetime) -> object:
    """一个键的原值按字段的样子转成认出来的值（records 认、按记住的认法认，用同一套转法）。"""
    if field == "who":
        return v.strip()[:WHO_MAX] if isinstance(v, str) and v.strip() else None
    if field in ("text", "title"):
        return (_plain(v)[:200] if field == "title" else _plain(v)) if isinstance(v, str) and v.strip() else None
    if field == "at":
        return _time(v, now) or None
    if field in ("id", "parent"):
        return str(v) if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) not in ("", "0") else None
    if field == "avatar":
        return _abs(str(v)) if _is_url(v) else None
    if field in ("likes", "replies"):
        return int(n) if (n := _num(v)) is not None else None
    return None


def sources(o: dict, f: dict, now: datetime) -> dict[str, str]:
    """认出的各字段是从对象里哪个键来的（相对路径，小写，点隔开）：记住认法用。"""
    out: dict[str, str] = {}
    flat = [(p, v) for p, v in _flat(o) if not p.endswith("#all")]
    for field in SOURCED:
        if field in f:
            hit = next((p for p, v in flat if value_of(field, v, now) == f[field]), None)
            if hit is not None:
                out[field] = hit
    return out


def _by_depth(fields: list[dict]) -> None:
    """平铺的树（每条写着缩进层数 depth / indent）：上级是前面最近一条层数更浅的。"""
    if not any("_depth" in f for f in fields):
        return
    stack: list[tuple[int, str]] = []
    for f in fields:
        d = f.get("_depth")
        if d is None:
            continue
        while stack and stack[-1][0] >= d:
            stack.pop()
        if stack and not f.get("parent"):
            f["parent"] = stack[-1][1]
        if f.get("id"):
            stack.append((d, f["id"]))


_SCRATCH = {"_depth", "_id_key", "_parents", "_top_ref", "_id_top", "_refs", "_text_key"}


def _own_ids(fields: list[dict]) -> list[dict]:
    """一张列表里各条自己的 id：每条都一样的值是外层的（文章 id、视频 id），不是这条的；
    这样没了 id 的，最外层的 xxx_id（reply_id）各条都不同就是自己的，上级改用里层别的字段。"""
    for f in fields:  # 正文叫 reply_content：同前缀的 reply_id 就是自己的（item_id 是文章的）
        prefix = str(f.get("_text_key", "")).rsplit("_", 1)[0]
        own = f.get("_refs", {}).get(f"{prefix}_id") if "_" in str(f.get("_text_key", "")) else None
        if own and str(own) not in ("", "0"):
            f["id"], f["_id_top"] = own, True
            f.pop("parent", None)
            if up := next((x for x in f.get("_parents", []) if x != own), None):
                f["parent"] = up
    for f in fields:  # 里层取到的 id（reply_info.item_id）比不过最外层的 xxx_id（reply_id）
        if f.get("id") and not f.get("_id_top") and f.get("_top_ref"):
            f.pop("id")
    ids = [f.get("id") for f in fields]
    if len(fields) >= 2 and ids[0] and all(i == ids[0] for i in ids):
        for f in fields:
            f.pop("id", None)
    tops = [f.get("_top_ref") for f in fields if not f.get("id")]
    if tops and all(tops) and len(set(tops)) == len(tops):  # 各条都不同才算自己的
        for f in fields:
            if not f.get("id") and f.get("_top_ref"):
                f["id"] = f["_top_ref"]
                f.pop("parent", None)
                if up := next((x for x in f.get("_parents", []) if x != f["id"]), None):
                    f["parent"] = up
    return fields


def _merge_same(items: list[dict]) -> list[dict]:
    """同一个响应里 id 相同的（同一条回复放了两份：一份带名字、一份不带）合成一条，互相补全。"""
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for it in items:
        key = str(it.get("id") or "")
        if not key or key.startswith("$") or key not in seen:
            out.append(it)
            if key and not key.startswith("$"):
                seen[key] = it
            continue
        first = seen[key]
        if it.get("_src"):  # 另一份是从哪张列表、哪些键认出的：记住认法时两份都学
            first.setdefault("_also", []).append({"path": it.get("path"), "_src": it["_src"]})
        for k, v in it.items():
            if k in ("_src", "_also"):
                continue
            if k == "parent" and str(v).startswith("$"):  # 按位置挂的上级：两份位置不同，不互补
                continue
            if v not in (None, "", []) and first.get(k) in (None, "", []):
                first[k] = v
    return out


def _flat(o: dict, prefix: str = "", depth: int = 0) -> list[tuple[str, object]]:
    """对象拍平成 (路径, 值)；对象的列表（下级）不进来，标量列表取第一个（url_list）。"""
    out: list[tuple[str, object]] = []
    for k, v in o.items():
        p = f"{prefix}.{k}".lstrip(".").lower()
        if isinstance(v, dict):
            if depth < DEPTH:
                out += _flat(v, p, depth + 1)
        elif isinstance(v, list):
            if v and all(not isinstance(x, (dict, list)) for x in v):
                out.append((p, v[0]))
                if _last(p) in _IMAGE:
                    out.append((p + "#all", [x for x in v if isinstance(x, str)]))
            elif v and isinstance(v[0], dict) and _last(p) not in _IMAGE and (joined := _segments(v)):
                out.append((p, joined))  # 富文本：正文分成几段 [{type, text}, …]
            elif v and isinstance(v[0], dict) and _last(p) in _IMAGE:  # 配图：[{url: …}]
                urls = [u for x in v if isinstance(x, dict) for u in (_first_url(x),) if u]
                if urls:
                    out.append((p, urls[0]))
                    out.append((p + "#all", urls))
        else:
            out.append((p, v))
    return out


SEGMENT_KEYS = ("text", "content", "c", "value")
_EMOJI = {"emoji", "emoticon", "sticker", "image", "emote"}
_CODE = re.compile(r"[a-z]+(?:_[a-z]+)+\d*")  # 像代号的一段（小写加下划线）：不是给人看的字  # 富文本片段里放字的键


def _segments(v: list) -> str:
    """富文本片段数组（[{type: 0, text: "…"}, {type: 2, text: "[表情]"} …]）连成一段字；不像就空。
    像：都是对象，至少一半有一个放字的键，而且字都不长（一段话被拆开，不是一条条的列表）。"""
    objs = [x for x in v if isinstance(x, dict)]
    parts = []
    for o in objs:
        t = next((o[k] for k in SEGMENT_KEYS if isinstance(o.get(k), str)), None)
        if t is not None:
            parts.append("[表情]" if _CODE.fullmatch(t.strip()) else t)  # 表情片段写的是代号（image_emoticon3）
        elif len(o) == 1 and isinstance(next(iter(o.values())), dict) and next(iter(o)).lower() in _EMOJI:
            parts.append("[表情]")  # 只有一个表情 / 图片对象的片段（{emoji: {…}}）
    if len(objs) != len(v) or len(parts) * 2 < len(objs) or not "".join(parts).strip():
        return ""
    if any(_meaningful_obj(o) for o in objs):  # 每个都有自己的作者 / 时间：是一条条的列表，不是片段
        return ""
    return "".join(parts)


def _meaningful_obj(o: dict) -> bool:
    keys = {k.lower() for k in o}
    return bool(keys & _WHO) or any(t in k for k in keys for t in _TIME)


def _first_url(o: dict) -> str:
    for v in o.values():
        if isinstance(v, str) and _is_url(v):
            return v
        if isinstance(v, list) and v and isinstance(v[0], str) and _is_url(v[0]):
            return v[0]
        if isinstance(v, dict) and (u := _first_url(v)):
            return u
    return ""


def _last(path: str) -> str:
    return path.rsplit(".", 1)[-1]


def _key(path: str) -> str:
    """字段名：值外面只包了一层 simpleText / runs / thumbnails 时取外层的名字。"""
    segs = path.split("#")[0].split(".")
    while len(segs) > 1 and segs[-1] in _WRAP:
        segs.pop()
    return segs[-1]


def _personal(key: str, tails: tuple[str, ...]) -> bool:
    """驼峰拼起来的「谁的什么」：authorName、ownerName、authorPhoto（小写后是 authorname、authorphoto）。"""
    return key.startswith(_USERISH) and key.endswith(tails)


def _is_url(v: object) -> bool:
    return isinstance(v, str) and (v.startswith(("http://", "https://", "//")) and " " not in v[:200])


def _num(v: object) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and re.fullmatch(r"\d+(\.\d+)?", v.strip()):
        return float(v)
    return None


def _time(v: object, now: datetime) -> str:
    n = _num(v)
    if n is not None:
        for low, scale in ((1e18, 1e9), (1e15, 1e6), (1e12, 1e3)):  # 纳秒、微秒、毫秒
            if low <= n < low * 10:
                n /= scale
                break
        if 9e8 <= n < 4.2e9:
            return datetime.fromtimestamp(n, UTC).astimezone().isoformat(timespec="seconds")
        return ""
    if isinstance(v, str) and 4 <= len(v) <= when.LONGEST:
        for fmt in ("%a %b %d %H:%M:%S %z %Y",):  # 微博、推特旧接口的写法
            try:
                return datetime.strptime(v, fmt).isoformat(timespec="seconds")
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).isoformat(timespec="seconds")
        except ValueError:
            at = when.parse(v, now)
            return when.iso(at) if at else ""
    return ""


def _plain(v: str) -> str:
    return " ".join(html.unescape(TAG.sub(" ", v)).split())


def _texty(key: str) -> bool:
    """正文字段：名字本身在 _TEXT 里，或按 snake_case 拆开后最后一个词是正文词（comment_content、note_text、reply_msg）。"""
    return key in _TEXT or key.rsplit("_", 1)[-1] in _TEXT_TAIL


_QUOTED = re.compile(r"^(?:.*(?:quote|origin|forward|retweet|repost|refer)|reply_to.*|parent_.+|ref_.+|target_.+)$")


def _quoted(path: str) -> bool:
    """路径经过引用 / 转发 / 被回复的那条（quoted_status、retweeted_status、parent_reply、div_reply_quote）：
    那里的作者、正文、时间是别人的。"""
    return any(_QUOTED.match(seg) for seg in path.split(".")[:-1])


def _userish(path: str) -> bool:
    """路径经过人的资料（user / author / reply_user / to_user）：那里的字是人的签名、名字，不是正文。"""
    return any(seg.startswith(_USERISH) or any(t in _USERISH for t in seg.split("_")[1:])
               for seg in path.split(".")[:-1])


def _fields(o: dict, now: datetime) -> dict:
    f: dict = {}
    texts: list[tuple[int, str, str]] = []
    others: list[tuple[int, str, str]] = []  # 引用里别人的话：自己没正文时才用
    flat = _flat(o)
    for path, v in flat:
        last = _key(path)
        if _quoted(path.split("#")[0]):
            if _texty(last) and isinstance(v, str) and v.strip() and not _is_url(v) and not _userish(path):
                others.append((len(v), _plain(v), last))
            continue
        if path.endswith("#all"):
            if last in _IMAGE and "images" not in f and isinstance(v, list) and len(v) > 1:
                f["images"] = [u if u.startswith("http") else "https:" + u for u in v[:20]]
            continue
        top = "." not in path
        if top and (last in _ID or last in _PARENT) and isinstance(v, (str, int)) and not isinstance(v, bool):
            f.setdefault("_refs", {})[last] = str(v)
        if last in _ID and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) and (top or "id" not in f) \
                and not _userish(path) and not (top and last in _ID_OWNER and f.get("_id_top") and
                                                f.get("_id_key") not in _ID_OWNER):
            f["_id_key"] = last
            f["id"] = str(v)
            f["_id_top"] = top
        elif last in _PARENT and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) not in ("", "0"):
            f.setdefault("parent", str(v))
            f.setdefault("_parents", []).append(str(v))
            if top:
                f.setdefault("_top_ref", str(v))  # 最外层的 xxx_id：自己没 id 时它就是自己的（reply_id）
        elif top and last in ("depth", "indent") and (n := _num(v)) is not None:
            f["_depth"] = int(n)
        elif top and last in _WHO_REF and isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) not in ("", "0"):
            f["_who_ref"] = str(v)  # 只写了作者的 id（作者另放在 user_list 这类表里）
        elif ((last in _AVATAR and (_userish(path) or "avatar" in path or "face" in path))
              or _personal(last, _PHOTO_TAIL)) and _is_url(v):
            f.setdefault("avatar", _abs(str(v)))
        elif (last in _WHO or last.endswith(_NAME_TAIL) or _personal(last, ("name",))) and isinstance(v, str) \
                and 0 < len(v.strip()) <= WHO_MAX \
                and not _is_url(v) and \
                (_userish(path) or last not in ("name", "author")) and "who" not in f:
            f["who"] = v.strip()
        elif last in _WHO and last in ("author",) and isinstance(v, str) and top and "who" not in f:
            f["who"] = v.strip()[:WHO_MAX]
        elif last in _LIKES and (n := _num(v)) is not None and "likes" not in f and not _userish(path):
            f["likes"] = int(n)
        elif last in _REPLIES and (n := _num(v)) is not None and "replies" not in f:
            f["replies"] = int(n)
        elif last in _PRICE and (n := _num(v)) is not None and "price" not in f:
            f["price"] = n
        elif last in _DURATION and ((n := _num(v)) is not None or (isinstance(v, str) and ":" in v)) \
                and "duration" not in f and not _userish(path):
            f["duration"] = v
        elif any(t in last for t in _TIME) and "at" not in f and not _userish(path) and (at := _time(v, now)):
            f["at"] = at
        elif last in _URL and _is_url(v) and "url" not in f and not _userish(path):
            f["url"] = _abs(str(v))
        elif last in _IMAGE and _is_url(v) and "image" not in f and not _userish(path):
            f["image"] = _abs(str(v))
        elif (last in _TITLE or last.endswith("_title")) and isinstance(v, str) and v.strip() and not _userish(path) \
                and "title" not in f and not _is_url(v):
            f["title"] = _plain(v)[:200]
        elif _texty(last) and isinstance(v, str) and v.strip() and not _is_url(v) and not _userish(path):
            texts.append((len(v), _plain(v), last))
        elif last == "name" and _userish(path) and isinstance(v, str) and "who" not in f and len(v) <= WHO_MAX:
            f["who"] = v.strip()
    if texts or others:
        _, f["text"], f["_text_key"] = max(texts or others)
    if f.get("title") and f.get("text") == f.get("title"):
        f.pop("text")
    if any(seg.startswith(_VIDEOISH) for k, _ in flat for seg in k.split(".")):
        f["_videoish"] = True
    return f


def _abs(url: str) -> str:
    return "https:" + url if url.startswith("//") else url


def _meaningful(f: dict) -> bool:
    has_words = bool(f.get("text") or f.get("title"))
    return (has_words and bool(f.get("who") or f.get("at") or f.get("url") or f.get("id"))) or \
        bool(f.get("who") and f.get("avatar"))


def _url_kind(url: str) -> str:
    """接口路径说明是评论 / 私信的：(comment / reply / review → comment，message / chat → message)。"""
    path = urllib.parse.urlsplit(url).path.lower() if url else ""
    if any(w in path for w in ("comment", "repl", "review")):
        return "comment"
    if any(w in path for w in ("message", "chat", "conversation", "/im/")):
        return "message"
    return ""


def _kind_of(fields: list[dict], path: str) -> str:
    n = len(fields)

    def share(cond) -> float:
        return sum(1 for f in fields if cond(f)) / n

    p = path.lower()
    if share(lambda f: "price" in f) >= 0.5:
        return "product"
    if share(lambda f: "duration" in f or (f.get("_videoish") and (f.get("title") or f.get("text")))) >= 0.5:
        return "video"
    if share(lambda f: not f.get("text") and not f.get("title") and f.get("who")) >= 0.5:
        return "user"
    talk = share(lambda f: f.get("text") and f.get("who")) >= 0.5
    if talk and (any(w in p for w in ("repl", "comment", "reviews")) or share(lambda f: "parent" in f) >= 0.3):
        return "comment"
    if talk and any(w in p for w in ("msg", "message", "chat", "conversation")):
        return "message"
    if talk:
        return "post"
    if share(lambda f: not f.get("who")) >= 0.5:  # 大多没写是谁的（新闻、卡片）：不是谁发的动态
        return "article"
    return "post"


def public(item: dict) -> dict:
    """存、给页面用的样子：去掉内部标记。"""
    return {k: v for k, v in item.items() if not k.startswith("_")}
