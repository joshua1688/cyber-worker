"""聊天软件里的引用回复交给助手；发视频带时长、宽高、缩略图，moov 挪到前面。"""
import io
import json
import struct

from cyber_worker.engine.notify import Bot, Notifier, quoted_head
from cyber_worker.engine.ports.notify import Inbound
from cyber_worker.infra.notify import discord, telegram, video_meta
from cyber_worker.infra.notify.im import card_words
from cyber_worker.infra.notify.inbound import ding_quote


def test_telegram_reply_reads_the_quoted_message(monkeypatch):
    bot = telegram.TelegramBot("1:abc", "42")
    monkeypatch.setattr(bot, "_images", lambda m: ())
    heard = []
    bot._on_message = heard.append
    reply = {"from": {"is_bot": True}, "caption": "第02集", "video": {"file_name": "第02集.mp4"}}
    quote, by, _ = bot._quoted({"text": "这个发我一下", "reply_to_message": reply})
    assert (quote, by) == ("第02集\n[视频：第02集.mp4]", "bot")
    part, by, _ = bot._quoted({"reply_to_message": {"from": {"id": 7}, "text": "一长段话"}, "quote": {"text": "长段"}})
    assert (part, by) == ("长段", "user")
    assert bot._quoted({"reply_to_message": {"forum_topic_created": {}}}) == ("", "", ())


def test_discord_reply_reads_the_referenced_message():
    ref = {"content": "清单", "author": {"id": "me"}, "attachments": [{"content_type": "video/mp4", "filename": "a.mp4"}]}
    assert discord.quote_text(ref) == "清单\n[视频：a.mp4]"


def test_feishu_card_and_dingtalk_reply_give_words():
    assert card_words({"body": {"elements": [{"tag": "markdown", "content": "5集都发你了"}, {"tag": "img"}]}}) == ["5集都发你了"]
    assert ding_quote({"text": {"content": "这个", "repliedMsg": {"content": {"text": "原话"}}}}) == {"quote": "原话"}
    assert ding_quote({"text": {"content": "这个"}}) == {}


def test_quote_goes_before_the_words_and_stays_out_of_status():
    said = []
    n = Notifier(say=lambda t: (said.append(t) or "r1", False))
    n.put(Bot("b", "Telegram", _Chan(), {"done"}))
    n.heard("b", Inbound("这个发我一下", "c", quote="第02集\n[视频：a.mp4]", quote_by="bot"))
    assert said == ["（引用助手说的：「第02集 [视频：a.mp4]」）这个发我一下"]
    assert quoted_head("x" * 400).endswith("…」）") and quoted_head("我说过", "user").startswith("（引用我自己说的")


def _atom(kind, body):
    return struct.pack(">I4s", 8 + len(body), kind) + body


def _mp4(offset_of_mdat_data):
    stco = _atom(b"stco", b"\0\0\0\0" + struct.pack(">II", 1, offset_of_mdat_data))
    return _atom(b"moov", _atom(b"trak", _atom(b"mdia", _atom(b"minf", _atom(b"stbl", stco)))))


def test_faststart_moves_moov_and_fixes_offsets():
    ftyp = _atom(b"ftyp", b"isom")
    mdat = _atom(b"mdat", b"DATA")
    data_at = len(ftyp) + 8
    moov = _mp4(data_at)
    fast = video_meta.faststart(ftyp + mdat + moov)
    assert [k for k, *_ in video_meta._atoms(fast)] == [b"ftyp", b"moov", b"mdat"]
    new_at = struct.unpack(">I", fast[fast.index(b"stco") + 12:fast.index(b"stco") + 16])[0]
    assert fast[new_at:new_at + 4] == b"DATA"
    already = ftyp + moov + mdat
    assert video_meta.faststart(already) == already


def test_telegram_video_carries_duration_size_and_thumbnail(monkeypatch, tmp_path):
    from PIL import Image
    folder = tmp_path / "第02集"
    folder.mkdir()
    video = folder / "第02集.mp4"
    video.write_bytes(b"x")
    (folder / "info.json").write_text(json.dumps({"seconds": 359.1, "width": 960, "height": 540}))
    Image.new("RGB", (1280, 720), "red").save(folder / "cover.jpg")
    sent = []
    monkeypatch.setattr(telegram, "multipart", lambda url, fields, files, **kw: sent.append((fields, files)) or {"ok": True})
    telegram.TelegramBot("1:abc", "42")._video("42", str(video))
    fields, files = sent[0]
    assert (fields["duration"], fields["width"], fields["height"]) == ("359", "960", "540")
    assert fields["thumbnail"] == "attach://thumb" and [f[0] for f in files] == ["video", "thumb"]
    assert files[0][1] == "第02集.mp4"
    assert Image.open(io.BytesIO(files[1][2])).size == (320, 180)


class _Chan:
    two_way = True
    state = ("connected", "")

    def send(self, notice):
        pass

    def reply(self, target, notice):
        pass

    def start(self, on_message):
        pass

    def stop(self):
        pass



def test_one_failed_video_does_not_stop_the_rest(monkeypatch, tmp_path):
    from cyber_worker.engine.ports.notify import Notice, NotifyError
    vids = []
    for i in range(3):
        v = tmp_path / f"第0{i + 1}集.mp4"
        v.write_bytes(b"x")
        vids.append(str(v))
    tries, notes = [], []

    def upload(url, fields, files, **kw):
        tries.append(files[0][1])
        if files[0][1] == "第02集.mp4":
            raise NotifyError("没传上去：网络断了或太慢（TimeoutError）")
        return {"ok": True}
    monkeypatch.setattr(telegram, "multipart", upload)
    monkeypatch.setattr(telegram, "call", lambda m, url, body=None, **kw: notes.append(body) or {"ok": True})
    bot = telegram.TelegramBot("1:abc", "42")
    try:
        bot.send(Notice("reply", "", "发你了", videos=tuple(vids)))
        raise AssertionError("没报错")
    except NotifyError as e:
        assert "第02集.mp4" in str(e)
    assert tries == ["第01集.mp4", "第02集.mp4", "第02集.mp4", "第03集.mp4"]  # 失败的重试一次，后面的照发
    assert any("「第02集.mp4」没传上去" in str(n.get("text")) and "重发" in str(n.get("text")) for n in notes)


def test_send_failures_are_logged_and_shown(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.studio.routes import notify as route
    st = SimpleNamespace(notify_errors={}, user_data=tmp_path)
    route.failed(st, "n2", "「第02集.mp4」没传上去")
    line = json.loads((tmp_path / "notify" / "errors.jsonl").read_text(encoding="utf-8"))
    assert line["bot"] == "n2" and "第02集" in line["error"]
    assert "有没发出去的：「第02集.mp4」" in route._recent_failure(st, "n2")
    assert route._recent_failure(st, "n1") == ""


def _movie(seconds, w, h, version=0):
    if version:
        mvhd = _atom(b"mvhd", b"\1\0\0\0" + b"\0" * 16 + struct.pack(">IQ", 1000, seconds * 1000) + b"\0" * 80)
    else:
        mvhd = _atom(b"mvhd", b"\0" * 12 + struct.pack(">II", 600, seconds * 600) + b"\0" * 80)

    def trak(kind, size):
        tkhd = _atom(b"tkhd", b"\0" * 76 + struct.pack(">II", size[0] << 16, size[1] << 16))
        hdlr = _atom(b"hdlr", b"\0" * 8 + kind + b"\0" * 12)
        return _atom(b"trak", tkhd + _atom(b"mdia", hdlr))
    moov = _atom(b"moov", mvhd + trak(b"soun", (0, 0)) + trak(b"vide", (w, h)))
    return _atom(b"ftyp", b"isom") + _atom(b"mdat", b"DATA") + moov


def test_meta_reads_the_mp4_itself_and_a_piece_has_its_own_thumbnail(monkeypatch, tmp_path):
    from PIL import Image
    assert video_meta.mp4_meta(_movie(490, 1280, 720)) == {"duration": 490, "width": 1280, "height": 720}
    assert video_meta.mp4_meta(_movie(7, 640, 360, version=1)) == {"duration": 7, "width": 640, "height": 360}
    assert video_meta.mp4_meta(b"not a video") == {}
    piece = tmp_path / "第02集 第2段.mp4"  # 切出来的一段：文件夹里没有 info.json
    piece.write_bytes(_movie(493, 960, 540))
    Image.new("RGB", (1280, 720), "red").save(tmp_path / "cover.jpg")
    Image.new("RGB", (640, 640), "blue").save(piece.with_suffix(".jpg"))
    sent = []
    monkeypatch.setattr(telegram, "multipart", lambda url, fields, files, **kw: sent.append((fields, files)) or {"ok": True})
    telegram.TelegramBot("1:abc", "42")._video("42", str(piece))
    fields, files = sent[0]
    assert (fields["duration"], fields["width"], fields["height"]) == ("493", "960", "540")
    assert Image.open(io.BytesIO(files[1][2])).size == (320, 320)


def test_meta_sums_the_fragments_of_a_fragmented_mp4():
    def full(kind, flags, body):  # 带 version + flags 的块
        return _atom(kind, b"\0" + flags.to_bytes(3, "big") + body)
    mvhd = full(b"mvhd", 0, b"\0" * 8 + struct.pack(">II", 1000, 0) + b"\0" * 80)  # 总时长 0
    tkhd = full(b"tkhd", 0, b"\0" * 8 + struct.pack(">I", 1) + b"\0" * 64 + struct.pack(">II", 640 << 16, 360 << 16))
    mdhd = full(b"mdhd", 0, b"\0" * 8 + struct.pack(">I", 15360) + b"\0" * 8)
    hdlr = full(b"hdlr", 0, b"\0" * 4 + b"vide" + b"\0" * 12)
    trex = full(b"trex", 0, struct.pack(">IIIII", 1, 1, 512, 0, 0))
    moov = _atom(b"moov", mvhd + _atom(b"trak", tkhd + _atom(b"mdia", mdhd + hdlr)) + _atom(b"mvex", trex))

    def moof(start, durations=None, count=0):
        tfhd = full(b"tfhd", 0, struct.pack(">I", 1))
        tfdt = full(b"tfdt", 0, struct.pack(">I", start))
        if durations:
            trun = full(b"trun", 0x100, struct.pack(">I", len(durations)) + b"".join(struct.pack(">I", d) for d in durations))
        else:  # 样本没写时长：用 trex 默认的 512
            trun = full(b"trun", 0, struct.pack(">I", count))
        return _atom(b"moof", _atom(b"traf", tfhd + tfdt + trun)) + _atom(b"mdat", b"x")
    data = _atom(b"ftyp", b"isom") + moov + moof(0, count=15360 * 60 // 512) + moof(15360 * 60, [15360 * 30, 15360 * 30])
    assert video_meta.mp4_meta(data) == {"duration": 120, "width": 640, "height": 360}
