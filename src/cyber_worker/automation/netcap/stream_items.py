"""流里的消息（WebSocket 消息、流式返回的事件）→ 一条条内容。

一条消息常常只带一条记录（一条弹幕、一句聊天），一条看不出哪一列是名字、哪一列是固定的类型名，
所以每个连接留最近的一批结构，按位置和字段分组（shapes.group_key），每来一条新的就连同之前的一起判断，只交出新的那几条。
有字段名的 JSON 先按字段名认（records），认不出再按形状认。"""

from __future__ import annotations

import re
from collections import OrderedDict, deque
from datetime import datetime

from cyber_worker.automation.netcap import irc, klink, msgpack_frames, protobuf, records, shapes, webcast
from cyber_worker.automation.netcap.model import WsMessage

WINDOW = 120        # 每组留最近这么多条结构一起判断
CONNECTIONS = 64    # 同时跟着这么多个连接，多了丢最久没动的
SEEN_MAX = 5000     # 每个连接记住这么多条已交出的，防止重复
TALK = "message"    # 流里的人话：聊天 / 弹幕类消息
_TOKEN = re.compile(r"^(?=.*\d)(?=.*[A-Z])(?=.*[a-z])[A-Za-z0-9_-]{12,}$")   # 随机编号（订阅 id 之类），不是人名
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")                     # 时间戳不是话


def junk(item: dict) -> bool:
    """按形状猜出来的「谁说了什么」其实是编号 + 时间（订阅确认、心跳）：不算内容。"""
    who, text = str(item.get("who") or ""), str(item.get("text") or "")
    return bool(_TOKEN.match(who)) or ((not text or bool(_STAMP.match(text))) and not item.get("title"))


def payloads(data: bytes, text: bool) -> list[tuple[object, bool]]:
    """一条消息里的数据：[(解析出的对象, 有没有字段名)]。认不出是空的。"""
    raw = shapes.unzip(data) or data
    if text or raw[:1] in (b"{", b"["):
        got = [(obj, True) for line in raw.splitlines() if (obj := records.parse_json(line)) is not None] \
            if b"\n" in raw.strip() else []
        if not got and (obj := records.parse_json(raw)) is not None:
            got = [(obj, True)]
        if got or text:
            return got
    packed = msgpack_frames.parse(data)   # MessagePack：带字段名（常是编号），先按字段名认
    if packed is not None:
        return [(o, True) for o in packed]
    return [(t, False) for t in protobuf.parse(raw)]


class _Conn:
    def __init__(self):
        self.groups: dict[str, deque[dict]] = {}
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.webcast = False  # 认出过直播推送帧：这条连接别的帧（心跳、路由）不再用形状去猜

    def fresh(self, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen[key] = None
        if len(self.seen) > SEEN_MAX:
            self.seen.popitem(last=False)
        return True


class StreamItems:
    """每个连接一份；feed 线程不安全，只在记录线程里调。"""

    def __init__(self):
        self._conns: OrderedDict[str, _Conn] = OrderedDict()
        self.klink = klink.KLink()   # 加密长连接的钥匙：从接口回复里学

    def _conn(self, exchange_id: str) -> _Conn:
        c = self._conns.get(exchange_id)
        if c is None:
            c = self._conns[exchange_id] = _Conn()
            if len(self._conns) > CONNECTIONS:
                self._conns.popitem(last=False)
        self._conns.move_to_end(exchange_id)
        return c

    def feed(self, exchange_id: str, m: WsMessage, now: datetime | None = None) -> list[dict]:
        if m.from_client or not m.data:
            return []
        conn = self._conn(exchange_id)
        out: list[dict] = []
        live = irc.decode(m.data.decode("utf-8", "replace")) if m.opcode == 1 else None  # IRC 文本（Twitch 等的聊天）
        opened = self.klink.open(exchange_id, m.data) if live is None and m.opcode == 2 else None  # 加密的长连接帧
        if opened is not None:
            live = [it for body in opened for it in (webcast.decode(body, m.t) or [])]
        elif live is None:
            live = webcast.decode(m.data, m.t)  # 直播推送（弹幕、礼物、进场…）先按事件名认
        if live is not None:
            conn.webcast = True
            for it in live:
                mark = str((it.get("who"), it.get("text"), it.get("at"), it.get("method")))
                if not it.get("at"):   # 推送里没写时间：用收到的时间
                    it["at"] = datetime.fromtimestamp(m.t).astimezone().isoformat(timespec="seconds")
                if conn.fresh(mark):
                    out.append(records.public(it))
            return out
        if conn.webcast:  # 直播流的心跳、路由帧：不是消息，别当内容
            return out
        for obj, named in payloads(m.data, m.opcode == 1):
            got = records.items_in(obj, now, single=True) if named else []
            if not got:
                got = self._by_shape(conn, obj)
            for it in got:
                if junk(it):
                    continue
                key = it.get("id") if not str(it.get("id", "")).startswith("$") else None
                key = str(key or (it.get("who"), it.get("text"), it.get("at")))
                if conn.fresh(key):
                    out.append(records.public({**it, "kind": it.get("kind") or TALK}))
        return out

    @staticmethod
    def _by_shape(conn: _Conn, tree: object) -> list[dict]:
        """这条消息碰到的组连同之前的一起判断，交出认出的全部：刚凑够能判断时之前那几条也补上，重复的由 fresh 去掉。"""
        touched: set[str] = set()
        for path, node in shapes.nodes(tree):
            key = shapes.group_key(path, node)
            conn.groups.setdefault(key, deque(maxlen=WINDOW)).append(node)
            touched.add(key)
        chosen = shapes.pick({k: list(conn.groups[k]) for k in touched}, TALK)
        return [x for found in chosen.values() for x in found if x is not None]
