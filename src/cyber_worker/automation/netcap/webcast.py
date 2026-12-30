"""直播推送 → 一条条「谁做了什么」（弹幕、礼物、进场、点赞、关注）。

直播的推送是一串「事件」：每条带一个能读的事件名，加一段内容。各家外面包法不同，事件本身是同一个样子：
- protobuf 帧里的方法名（WebcastChatMessage …），内容没有字段名；
- 带包头的帧拆开（见 packets）后是 JSON，事件名在 cmd / type / method 这类字段里（DANMU_MSG、SEND_GIFT …），
  内容里有时再塞一段 base64 的 protobuf。
事件名说明是哪种事；内容里按形状认：
- 谁：带头像网址、又有一个像昵称的字的那块结构（往里找，不管第几层），昵称取那块直接挂着的那句；
- 说了什么（只有弹幕要）：不在「谁」那块里、最浅的那句话；
- 什么时候：最浅的那个时间戳。
字段位置、哪家平台都不写死。认不出事件名就交回空，让上层按原来的办法认。"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterator
from datetime import datetime

from cyber_worker.automation.netcap import msgpack_frames, packets, protobuf, records, stt, tars
from cyber_worker.automation.netcap.shapes import epoch_of, is_human_text, is_url, unzip

_MESSAGE_NAME = re.compile(r"^[A-Z][A-Za-z]*(?:Message|Msg)$")  # WebcastChatMessage / XxxMsg
# 事件名还可以是三个词以上的驼峰名（CommonActionSignalComment）；只在「旁边有一块内容」时才这么认，昵称不受影响
_PB_METHOD = re.compile(r"^[A-Z][A-Za-z]*(?:Message|Msg)$|^[A-Z][a-z]+(?:[A-Z][a-z0-9]+){2,}$")
# DANMU_MSG / SEND_GIFT / XxxMessage；前面可以带命名空间（App\\Events\\ChatMessageEvent），结尾是 Event 的也算
_JSON_EVENT = re.compile(r"^(?:[A-Za-z0-9_]+[\\./:])*(?:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z][A-Za-z]*(?:Message|Msg|Event))$")
_NAMESPACE = re.compile(r"^.*[\\./:]")
_EVENT_KEYS = ("cmd", "type", "method", "event", "msg_type_name", "action")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{3,8}$")
_HEX = re.compile(r"^[0-9a-f]{8,}$")
_PATH = re.compile(r"^[\w.-]+/[\w./-]+$")                        # webcast/anchor_fans_tag_v2.png：资源路径
_SENTENCE = re.compile(r"[，。！？；：,!?;]")                      # 带句读的是一句话（提示语），不是昵称
_IDENT = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")          # chat_rtf_content：程序里的名字
_B64 = re.compile(r"^[A-Za-z0-9+/_-]{24,}={0,2}$")
_NOT_NAME = ("勋章", "等级", "level", "badge")
_PLACEHOLDER = {"unknown", "null", "none", "undefined", "default", "nil", "n/a"}  # 没填时的占位词，不是名字
_NAME_KEYS = ("uname", "nickname", "nick_name", "nick", "nn", "name", "display_name", "username")
_TEXT_KEYS = ("content", "text", "txt", "msg", "message", "danmu", "comment")
# 只有编号、没有事件名的推送（虎牙：TARS 里的 iUri）：编号 → 哪种事。数字取自它公开的结构定义。
NUMBERED = {1400: "弹幕", 6501: "礼物", 6502: "礼物", 6110: "进场", 6111: "进场"}
_NICK_MAX = 30
AROUND = 86400            # 事件时间离收到的时候不超过这么多秒
_OWNER_DEPTH = 6          # 「谁」那块最深在第几层
_DECOR = re.compile(r"badge|medal|icon|emote|emoji|sticker|gift|decorat|pendant|frame|effect", re.I)  # 带图的装饰，不是人
_AVATAR_REACH = 2         # 头像在那块里面最多隔几层
_SKIP = ("sort", "rank", "stat", "sync", "seq", "banner", "entrance", "score", "count", "online", "watched",
         "notice", "widget", "update", "change", "room_real")
_KINDS = (("like", "点赞"), ("chat", "弹幕"), ("comment", "弹幕"), ("danmaku", "弹幕"), ("danmu", "弹幕"),
          ("gift", "礼物"), ("dgb", "礼物"), ("member", "进场"), ("enter", "进场"), ("entry", "进场"), ("interact", "互动"),
          ("social", "关注"), ("follow", "关注"), ("subscribe", "关注"))


def _kind_of(event: str) -> str:
    if event.startswith("#") and event[1:].isdigit():
        return NUMBERED.get(int(event[1:]), "")
    low = _NAMESPACE.sub("", event).lower()   # 只看最后一段：命名空间里的词不算
    if any(w in low for w in _SKIP):
        return ""
    return next((zh for word, zh in _KINDS if word in low), "")


# ---------- 找事件 ----------
def _pb_events(tree: object) -> Iterator[tuple[str, object]]:
    """protobuf：一条事件 = 一个结构里有方法名、还有一块内容。"""
    if isinstance(tree, dict):
        name = next((v for v in tree.values() if isinstance(v, str) and _PB_METHOD.match(v)), "")
        body = next((v for v in tree.values() if isinstance(v, dict)), None) if name else None
        if body is not None:
            yield name, body
            return
        for v in tree.values():
            yield from _pb_events(v)
    elif isinstance(tree, list):
        for x in tree:
            yield from _pb_events(x)


def _json_events(tree: object, depth: int = 0) -> Iterator[tuple[str, object]]:
    """JSON：一条事件 = 一个对象里 cmd / type … 是事件名，其余是内容。"""
    if depth > 4:
        return
    if isinstance(tree, dict):
        name = next((tree[k] for k in _EVENT_KEYS if isinstance(tree.get(k), str) and _JSON_EVENT.match(tree[k])), "")
        if name:
            yield name, {k: _expand(v) for k, v in tree.items() if tree.get(k) is not name}
            return
        for v in tree.values():
            yield from _json_events(v, depth + 1)
    elif isinstance(tree, list):
        for x in tree:
            yield from _json_events(x, depth + 1)


def _expand(v: object, depth: int = 0) -> object:
    """内容里塞着 base64 的 protobuf（B站 V2 消息的 pb）、或一整段 JSON 字符串：解开换进来。"""
    if depth > 6:
        return v
    if isinstance(v, dict):
        return {k: _expand(x, depth + 1) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x, depth + 1) for x in v]
    if isinstance(v, str) and v[:1] in ("{", "[") and (obj := records.parse_json(v.encode())) is not None:
        return _expand(obj, depth + 1)
    if isinstance(v, str) and _B64.match(v):
        try:
            raw = base64.b64decode(v + "=" * (-len(v) % 4), altchars=b"-_" if "-" in v or "_" in v else None)
            tree = protobuf.decode(raw)
        except (binascii.Error, ValueError, IndexError):
            return v
        if isinstance(tree, dict) and any(isinstance(s, str) and is_human_text(s) for s, _ in _strings(tree)):
            return tree
    return v


def _numbered(tree: object, depth: int = 0) -> Iterator[tuple[str, object]]:
    """没有事件名的推送：结构的头两个字段里有个编号在 NUMBERED 里、旁边一块内容，就是一条事件。"""
    if depth > 6:
        return
    if isinstance(tree, dict):
        uri = next((tree[k] for k in (0, 1, "0", "1") if isinstance(tree.get(k), int) and tree[k] in NUMBERED), None)
        body = next((v for v in tree.values() if isinstance(v, dict)), None) if uri is not None else None
        if body is not None:
            yield f"#{uri}", body
            return
        for v in tree.values():
            yield from _numbered(v, depth + 1)
    elif isinstance(tree, list):
        for x in tree:
            yield from _numbered(x, depth + 1)


def _structs(body: bytes) -> list[object]:
    """一个包的正文：JSON 或 MessagePack。"""
    if (obj := records.parse_json(body)) is not None:
        return [obj]
    return msgpack_frames.parse(body) or []


def _events(data: bytes) -> Iterator[tuple[str, object]] | None:
    said = stt.messages(data)
    if said is not None:   # 「键@=值/」格式：事件名就是 type
        return ((m["type"], m) for m in said if m.get("type"))
    try:
        numbered = list(_numbered(tars.decode(data)))
    except tars.TarsError:
        numbered = []
    if numbered:
        return iter(numbered)
    bodies = packets.split(data)
    if bodies is not None:
        objs = [o for b in bodies for o in _structs(b)]
        if objs:
            return (e for o in objs for e in _json_events(o))
    packed = msgpack_frames.parse(data)
    if packed is not None:   # MessagePack 里也可能写着事件名；没有就交回空，让上层按形状认
        found = [e for o in packed for e in _json_events(o)]
        return iter(found) if found else None
    raw = unzip(data) or data
    if raw[:1] in (b"{", b"[") and (obj := records.parse_json(raw)) is not None:
        return _json_events(obj)
    try:
        frames = protobuf.parse(raw)
    except (ValueError, IndexError):
        return None
    return (e for f in frames for e in _pb_events(f))


# ---------- 谁、说了什么、什么时候 ----------
def _strings(node: object, depth: int = 0) -> Iterator[tuple[str, int]]:
    if isinstance(node, dict):
        for v in node.values():
            yield from _strings(v, depth + 1)
    elif isinstance(node, list):   # 重复字段（一串头像地址）里的不算多一层
        for v in node:
            yield from _strings(v, depth)
    elif isinstance(node, str) and node.strip():
        yield node, depth


def _loose_name(s: str) -> bool:
    """可能是昵称：短、不是编号 / 网址 / 资源路径 / 颜色 / 模板 / 程序里的名字、不是带句读的一句话（提示语）。
    「🌈08」「$」「睡不醒。」这种也算。"""
    t = s.strip()
    return 0 < len(t) <= _NICK_MAX and not t.isdigit() and not is_url(t) and not _avatarish(t) \
        and not _PATH.match(t) and not _COLOR.match(t) and not _HEX.match(t) and not _IDENT.match(t) \
        and not _JSON_EVENT.match(t) and not _MESSAGE_NAME.match(t) and t.lower() not in _PLACEHOLDER \
        and "{" not in t and "<%" not in t \
        and not (len(t) > 10 and _SENTENCE.search(t)) and not any(w in t for w in _NOT_NAME)


def _nameish(s: str) -> bool:
    """更像昵称：还是人话。"""
    return _loose_name(s) and is_human_text(s)


def _avatarish(s: str) -> bool:
    return is_url(s) or s.lower().split("?")[0].endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))


def _direct_name(d: dict) -> str | None:
    """那块直接挂着的昵称：有 name / uname 这类字段名的先看它；再看像人话的（取最短）；再看别的短字。"""
    named = [d[k] for k in _NAME_KEYS if isinstance(d.get(k), str) and _loose_name(d[k])]
    if named:
        return named[0]
    for ok in (_nameish, _loose_name):
        plain = [v for v in d.values() if isinstance(v, str) and ok(v)]
        if plain:
            return min(plain, key=len)
    return None


def _owner(payload: object) -> tuple[dict | None, str | None]:
    """「谁」那块：直接挂着像昵称的字、里面（不超过两层）有头像网址。外层套着里层、两层都像时取里层
    （外层那句往往是弹幕正文）；剩下的取最浅的，同层有大 id 的优先。"""
    found: list[tuple[int, int, dict, str, tuple[int, ...]]] = []   # (深度, 有没有 id, 那块, 昵称, 祖先)
    stack: list[tuple[object, int, tuple[int, ...]]] = [(payload, 0, ())]
    while stack:
        node, depth, above = stack.pop()
        if depth > _OWNER_DEPTH:
            continue
        if isinstance(node, dict):
            name = _direct_name(node)
            if name and any(_avatarish(s) for s, d in _strings(node) if d <= _AVATAR_REACH):
                has_id = any(isinstance(v, int) and not isinstance(v, bool) and v > 1_000_000 for v in node.values())
                found.append((depth, 0 if has_id else 1, node, name, above))
            stack += [(v, depth + 1, (*above, id(node))) for k, v in node.items() if not _DECOR.search(str(k))]
        elif isinstance(node, list):
            stack += [(v, depth + 1, (*above, id(node))) for v in node]
    outer = {a for *_, above in found for a in above}
    inner = [f for f in found if id(f[2]) not in outer]
    if not inner:
        return _named_owner(payload)
    best = min(inner, key=lambda f: (f[0], f[1]))
    return best[2], best[3]


def _named_owner(payload: object) -> tuple[dict | None, str | None]:
    """没有带头像的那块：最浅的、写着 nickname / nn 这类字段名的那块；再没有就取最外层直接挂着的短名字。"""
    level: list[object] = [payload]
    for _ in range(4):
        for n in level:
            if isinstance(n, dict):
                name = next((n[k] for k in _NAME_KEYS if isinstance(n.get(k), str) and _loose_name(n[k])), None)
                if name:
                    return n, name
        level = [v for n in level for v in (n.values() if isinstance(n, dict) else n if isinstance(n, list) else ())
                 if isinstance(v, (dict, list))]
    if isinstance(payload, dict) and all(isinstance(k, int) for k in payload):   # 没有字段名（TARS / protobuf）
        names = [v for v in payload.values() if isinstance(v, str) and _nameish(v)]
        if len(names) == 1:
            return payload, names[0]
    return None, None


def _said(s: str) -> bool:
    """弹幕正文：「666」、表情也算，只排开网址、事件名、模板、编号、颜色、一整段数据。"""
    t = s.strip()
    return bool(t) and not is_url(t) and not _JSON_EVENT.match(t) and not _PB_METHOD.match(t) and "{" not in t \
        and t.lower() not in _PLACEHOLDER and not _COLOR.match(t) and not _HEX.match(t) and not _IDENT.match(t) \
        and "<%" not in t and len(t) <= 500


def _text(payload: object, owner: dict | None) -> str | None:
    """不在「谁」那块里、最浅的那句话；JSON 里有 content / text 这类字段名的先看它们。"""
    level: list[object] = [payload]
    for _ in range(4):
        keyed = [n[k] for n in level if isinstance(n, dict) for k in _TEXT_KEYS if isinstance(n.get(k), str)]
        hit = next((s for s in keyed if _said(s)), None)
        if hit:
            return hit
        loose = [v for n in level for v in (n.values() if isinstance(n, dict) else n if isinstance(n, list) else ())
                 if isinstance(v, str) and _said(v)]
        if loose:
            return loose[0]
        level = [v for n in level if n is not owner
                 for v in (n.values() if isinstance(n, dict) else n if isinstance(n, list) else ())
                 if isinstance(v, (dict, list)) and v is not owner]
    return None


def _at(payload: object, around: float | None) -> str | None:
    """最浅的那个时间戳；收到的时候（around）前后一天以内才算（13 位的用户 id 看着也像毫秒时间）。"""
    level: list[object] = [payload]
    for _ in range(3):
        for n in level:
            for v in (n.values() if isinstance(n, dict) else n if isinstance(n, list) else ()):
                sec = epoch_of(v)
                if sec is not None and (around is None or abs(sec - around) <= AROUND):
                    return datetime.fromtimestamp(sec).astimezone().isoformat(timespec="seconds")
        level = [v for n in level for v in (n.values() if isinstance(n, dict) else n if isinstance(n, list) else ())
                 if isinstance(v, (dict, list))]
    return None


def decode(data: bytes, around: float | None = None) -> list[dict] | None:
    """一帧 → 认出的事件；不是直播推送（认不出事件名）就交回 None，让上层照原来的办法认。"""
    events = _events(data)
    if events is None:
        return None
    out: list[dict] = []
    saw = False
    for event, payload in events:
        saw = True
        kind = _kind_of(event)
        if not kind:
            continue
        owner, who = _owner(payload)
        text = _text(payload, owner) if kind == "弹幕" else None  # 进场、点赞的「来了」是固定文案，不是谁说的话
        if not text and (kind == "弹幕" or not who):              # 认不出谁、又没话的（榜单、统计）没用
            continue
        rec = {"kind": kind, "method": event}
        if who:
            rec["who"] = who
        if text:
            rec["text"] = text
        if at := _at(payload, around):
            rec["at"] = at
        out.append(rec)
    return out if saw else None
