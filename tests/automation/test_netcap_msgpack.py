"""没有说明书的 MessagePack：跳过包头、解压、不把 protobuf 误认成它；推送里按字段名认出谁说了什么。"""
from __future__ import annotations

import json
import struct
import zlib

import msgpack

from cyber_worker.automation.netcap import msgpack_frames
from cyber_worker.automation.netcap.model import WsMessage
from cyber_worker.automation.netcap.stream_items import StreamItems


def _frame(obj: object, head: bytes = struct.pack("<HHI", 512, 1, 0), zipped: bool = False) -> bytes:
    body = msgpack.packb(obj)
    return head + (zlib.compress(body) if zipped else body)


def test_header_of_any_length_is_skipped() -> None:
    for head in (b"", b"\x01\x02", struct.pack("<HHI", 533, 1, 0), b"\x00" * 12):
        assert msgpack_frames.parse(_frame({"reason": "ok", "result": 0}, head)) == [{"reason": "ok", "result": 0}]


def test_compressed_body_after_header() -> None:
    assert msgpack_frames.parse(_frame({"msg": "你好"}, zipped=True)) == [{"msg": "你好"}]


def test_numbered_keys_become_text_and_json_strings_open() -> None:
    got = msgpack_frames.parse(_frame({4: "内容", "data": '{"a": 1}', 5: b"\xff\xfe"}))
    assert got == [{"4": "内容", "data": {"a": 1}, "5": None}]


def test_other_binary_is_not_taken() -> None:
    protobuf = b"\x0a\x05hello\x10\x96\x01\x1a\x03\x08\x01\x10\x02"
    assert msgpack_frames.parse(protobuf) is None
    assert msgpack_frames.parse(msgpack.packb(12345)) is None          # 单个数字不是结构
    assert msgpack_frames.parse(msgpack.packb({"a": 1}) + b"\x00") is None   # 没正好解完
    assert msgpack_frames.parse(msgpack.packb({1: 2, 3: 4})) is None   # 没有像样的字段名或文字


def test_chat_history_gives_who_and_text_but_not_name_lists() -> None:
    chats = [{"uid": 1000 + i, "content": f"第{i}句话", "time": f"2026-12-15 0{i}:00:00", "nick": f"路人{i}"} for i in range(3)]
    viewers = [{"uid": 2000 + i, "name": f"观众{i}", "purl": "http://x.invalid/a.png", "score": i} for i in range(5)]
    history = _frame({"result": 0, "data": json.dumps({"chats": chats}, ensure_ascii=False)})
    vip = _frame({"viplist": viewers, "badgename": "勋章名", "_notify_type": "send_uid"})
    s = StreamItems()
    out = [it for t, data in ((1.0, history), (2.0, vip), (3.0, vip)) for it in s.feed("c1", WsMessage(t, False, 2, 0, data))]
    assert [(i["who"], i["text"]) for i in out] == [(f"路人{i}", f"第{i}句话") for i in range(3)]

