"""交差时附上文件：哪些能发、放进文件卡片、只回到派活的聊天软件会话、各渠道按文件发。"""
import time

import pytest

from cyber_worker.automation.agent.notice_cards import body_of
from cyber_worker.automation.agent.tools import attach
from cyber_worker.engine import planner
from cyber_worker.engine.notify import Bot, Notifier
from cyber_worker.engine.planner.prompt import describe
from cyber_worker.engine.planner.situation import Rejected
from cyber_worker.engine.ports.notify import Inbound, Notice
from cyber_worker.infra.notify import telegram
from cyber_worker.infra.notify.render import TELEGRAM, sequence


def test_only_plain_files_in_home_can_be_sent(tmp_path):
    ok = tmp_path / "视频" / "a.mp4"
    ok.parent.mkdir()
    ok.write_bytes(b"x")
    hidden = tmp_path / ".ssh" / "id"
    hidden.parent.mkdir()
    hidden.write_bytes(b"k")
    db = tmp_path / "state.db"
    db.write_bytes(b"d")
    assert attach.refused(str(ok), home=tmp_path) == ""
    assert "隐藏" in attach.refused(str(hidden), home=tmp_path)
    assert "数据库" in attach.refused(str(db), home=tmp_path)
    assert "没找到" in attach.refused(str(tmp_path / "没有.mp4"), home=tmp_path)
    assert "系统放东西的地方" in attach.refused("/etc/hosts", home=tmp_path)


def test_attached_files_land_on_the_files_card(tmp_path, monkeypatch):
    monkeypatch.setattr(attach.Path, "home", lambda: tmp_path)
    f = tmp_path / "报告.pdf"
    f.write_bytes(b"%PDF")
    rows = []
    rt = type("RT", (), {"_list_files": {}, "_files_row": lambda self, run, row: rows.append(row)})()
    assert "没找到" in attach.problems([str(tmp_path / "x.pdf")])
    assert attach.problems([str(f)]) == ""
    attach.attach(rt, None, [str(f), str(f)])
    assert len(rows) == 1 and rows[0]["ext"] == "PDF" and rows[0]["status"] == "done"
    assert rt._list_files[rows[0]["id"]] == str(f.resolve())  # 卡片上「打开 / 在文件夹中显示」按编号找得到


def test_files_form_takes_one_or_several_paths():
    form = planner.tools.control.files_form
    assert form("/a/b.mp4") == ["/a/b.mp4"]
    assert form(["「/a/b.mp4」", " "]) == ["/a/b.mp4"]
    with pytest.raises(Rejected):
        form({"path": "/a"})


def test_done_files_are_sent_back_only_to_the_chat_that_asked(tmp_path):
    vid, doc = tmp_path / "第02集.mp4", tmp_path / "报告.pdf"
    vid.write_bytes(b"v")
    doc.write_bytes(b"p")
    card = {"kind": "files", "items": [
        {"id": "l-1", "name": vid.name, "status": "done", "path": str(vid)},
        {"id": "l-2", "name": doc.name, "status": "done", "path": str(doc)},
        {"id": "x", "name": "没下完.zip", "status": "going", "path": str(tmp_path / "没下完.zip")}]}
    body, _, videos, attached = body_of("发你了", [card], tmp_path, tmp_path)
    assert attached == [str(vid), str(doc)] and videos == [] and "第02集.mp4" in body

    n = Notifier(say=lambda t: ("r1", False))
    ch, other = _Chan(), _Chan()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.put(Bot("o", "飞书", other, {"done"}))
    n.heard("b", Inbound("把视频发我", "c"))
    n.event("end", {"run_id": "r1", "task": True, "status": "done", "title": "发视频", "text": "发你了",
                    "body": body, "attachments": attached})
    assert _wait(lambda: ch.replies)
    reply = ch.replies[-1][1]
    assert reply.videos == (str(vid),) and reply.files == (str(doc),)
    assert _wait(lambda: other.sent) and other.sent[-1].videos == () and other.sent[-1].files == ()


def test_telegram_sends_files_as_documents(monkeypatch, tmp_path):
    uploads, calls = [], []
    monkeypatch.setattr(telegram, "multipart", lambda url, fields, files, **kw: uploads.append(
        (url.rsplit("/", 1)[1], [f[0] for f in files])) or {"ok": True})
    monkeypatch.setattr(telegram, "call", lambda m, url, body=None, **kw: calls.append(
        (url.rsplit("/", 1)[1], body)) or {"ok": True})
    doc, big = tmp_path / "报告.pdf", tmp_path / "大.zip"
    doc.write_bytes(b"p")
    big.write_bytes(b"x" * 11)
    monkeypatch.setattr(telegram, "VIDEO_MAX", 10)
    notice = Notice("reply", "", "给你", files=(str(doc), str(big)))
    assert sequence(notice, TELEGRAM)[-1] == ("files", [str(doc), str(big)])
    telegram.TelegramBot("1:abc", "42").send(notice)
    assert ("sendDocument", ["document"]) in uploads
    assert any("文件「大.zip」" in str(b.get("text")) for m, b in calls if m == "sendMessage")


def test_planner_is_told_where_the_words_came_from():
    s = planner.Situation(task="把视频发我", source="Telegram")
    text = describe(s)
    assert "在Telegram里发来的" in text and "finish 的 files" in text
    assert "里发来的这句话" not in describe(planner.Situation(task="把视频发我"))


class _Chan:
    two_way = True
    state = ("connected", "")

    def __init__(self):
        self.sent, self.replies = [], []

    def send(self, notice):
        self.sent.append(notice)

    def reply(self, target, notice):
        self.replies.append((target, notice))

    def start(self, on_message):
        pass

    def stop(self):
        pass


def _wait(cond):
    end = time.monotonic() + 2
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()



def test_files_card_is_named_by_kind_and_sent_ones_are_not_listed_again(tmp_path):
    vid = tmp_path / "第02集.mp4"
    vid.write_bytes(b"v")
    card = {"kind": "files", "items": [{"id": "v-1", "name": vid.name, "kind": "video", "status": "done",
                                        "path": str(vid), "size": 9 << 20}]}
    body = body_of("发你了", [card], tmp_path, tmp_path)[0]
    assert "**视频**" in body and "第02集.mp4" in body and "文件" not in body  # 别的会话：列出来
    mine, _, _, attached = body_of("发你了", [card], tmp_path, tmp_path, sent=True)
    assert attached == [str(vid)] and mine == "发你了"  # 派活的会话：视频本身跟着发，不再列

    mixed = {"kind": "files", "items": [*card["items"], {"id": "x", "name": "a.zip", "kind": "other", "status": "going"}]}
    assert "**文件**" in body_of("", [mixed], tmp_path, tmp_path)[0]


def test_bare_links_stop_at_chinese_punctuation_on_telegram():
    html_ = TELEGRAM.render("打开 http://127.0.0.1:8765/a.html?hard=1&from=1，把第 1 关过了")[0]
    assert '<a href="http://127.0.0.1:8765/a.html?hard=1&amp;from=1">' in html_ and "</a>，把第" in html_
    title = TELEGRAM.render("正文", title="做完了：看 www.example.com，好")[0]
    assert "</a>，好" in title
