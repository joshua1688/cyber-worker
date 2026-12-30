"""推送到聊天软件：Markdown 解析、各平台渲染器、选项变按钮、斜杠命令、卡片转消息、Telegram 发送。"""
import json
import time

import pytest

from cyber_worker.automation.agent.notice_cards import body_of
from cyber_worker.engine import markup as mk
from cyber_worker.engine.notify import Bot, Notifier, asked, is_took_line, took_line
from cyber_worker.engine.ports.notify import Button, Inbound, Notice, NotifyError
from cyber_worker.infra.notify import render, telegram

DOC = """# 今天的结果

找到 **3 处**，见 [原视频](https://example.com/v)。

1. 第一处
   - 细节 `a<b`
2. 第二处

> [!WARNING]
> 别外传

| 名字 | 次数 |
| --- | --- |
| 张三 | 2 |

```python
print(1)
```"""


def test_markup_parses_blocks_and_nesting():
    bs = mk.parse(DOC)
    kinds = [type(b).__name__ for b in bs]
    assert kinds == ["Heading", "Para", "ListBlock", "Quote", "Table", "Code"]
    lst = bs[2]
    assert lst.ordered and lst.items[0].children[0].items[0].text == "细节 `a<b`"
    assert bs[3].alert == "WARNING" and bs[4].rows == [["张三", "2"]]


def test_telegram_html_escapes_and_degrades():
    out = "\n\n".join(render.TELEGRAM.render(DOC, "标题"))
    assert out.startswith("<b>标题</b>")
    assert "<b>今天的结果</b>" in out and "<b>3 处</b>" in out
    assert '<a href="https://example.com/v">原视频</a>' in out
    assert "<code>a&lt;b</code>" in out  # 尖括号转义
    assert "<blockquote>⚠️ <b>注意</b>：别外传</blockquote>" in out
    assert "• <b>张三</b>　次数：2" in out  # 有中文的表：一行一条（手机上全角字等宽排不齐）
    ascii_table = render.TELEGRAM.render("| id | n |\n| --- | --- |\n| a | 1 |")[0]
    assert ascii_table.startswith("<pre><code>id")  # 纯英文数字的窄表：等宽
    assert '<pre><code class="language-python">print(1)</code></pre>' in out
    assert "#" not in out.split("</b>")[1].split("\n")[0]


def test_wide_table_becomes_one_row_per_line_and_plain_has_no_marks():
    wide = "| 名字 | 说明 |\n| --- | --- |\n| 张三 | " + "很长的说明" * 12 + " |"
    assert "• <b>张三</b>" in render.TELEGRAM.render(wide)[0]
    flat = render.plain(Notice("done", "做完了", body=DOC))
    assert "**" not in flat and "<" not in flat.replace("a<b", "") and "张三" in flat


def test_long_text_is_split_without_breaking_blocks():
    doc = "\n\n".join(f"第 {i} 段" + "字" * 300 for i in range(40))
    chunks = render.TELEGRAM.render(doc)
    assert len(chunks) > 1 and all(len(c) <= render.TELEGRAM.limit for c in chunks)
    assert sum(c.count("第 ") for c in chunks) == 40
    wecom = render.WECOM.render(doc)
    assert all(len(c.encode()) <= render.WECOM.limit for c in wecom)


def test_platforms_get_their_own_dialect():
    ding = render.DINGTALK.render(DOC)[0]
    assert "```" not in ding and "- **张三**" in ding
    wecom = render.WECOM.render(DOC)[0]
    assert "• " in wecom or "1. 第一处" in wecom
    discord = render.DISCORD.render(DOC)[0]
    assert "```python" in discord and "> ⚠️ **注意**：别外传" in discord


def test_options_become_buttons_with_text_fallback():
    n = asked("要哪种？", [{"title": "视频分析", "detail": "先下载"}, {"title": "只下载"}], doing="一个链接")
    assert [b.reply for b in n.buttons] == ["1", "2"] and n.buttons[0].label.startswith("1. 视频分析")
    assert "回个序号" in n.text and "**视频分析**" in n.body
    assert render.DISCORD.buttons_text(n.buttons) == "回「1」「2」就行"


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


def test_slash_commands_are_not_tasks_and_results_carry_media():
    said = []
    n = Notifier(say=lambda t: (said.append(t) or "r1", False))
    ch = _Chan()
    n.put(Bot("b", "Telegram", ch, {"done", "review"}))
    n.heard("b", Inbound("/start", "c"))
    n.heard("b", Inbound("/help@CyberBot", "c"))
    n.heard("b", Inbound("/foo", "c"))
    assert said == [] and _wait(lambda: len(ch.replies) == 3)
    assert "不认识「/foo」" in ch.replies[2][1].markdown
    n.heard("b", Inbound("分析一下", "c"))
    n.event("end", {"run_id": "r1", "task": True, "status": "done", "title": "分析", "text": "好了",
                    "body": "好了\n\n### 分镜", "images": ["/x.jpg"], "videos": []})
    assert _wait(lambda: any(r[1].images == ("/x.jpg",) for r in ch.replies))
    n.review_added(7, "家庭群", "晚上好")
    assert _wait(lambda: ch.sent and ch.sent[-1].buttons == (Button("照这样发", "发 7"), Button("不发", "不发 7")))


def test_cards_turn_into_markdown_images_and_videos(tmp_path):
    vids = tmp_path / "videos"
    (vids / "徒步").mkdir(parents=True)
    (vids / "徒步" / "grid.jpg").write_bytes(b"jpg")
    cap = tmp_path / "captures"
    (cap / "d").mkdir(parents=True)
    (cap / "d" / "a.png").write_bytes(b"png")
    edits = tmp_path / "edits" / "剪好"
    edits.mkdir(parents=True)
    (edits / "剪好.mp4").write_bytes(b"mp4")
    video = {"kind": "video", "title": "徒步", "seconds": 75, "grids": ["徒步/grid.jpg"],
             "summary": {"overall": "爬山", "parts": [{"start": 0, "end": 30, "text": "出发"}]},
             "shots": [{"n": 1, "start": 0, "text": "走吧"}, {"n": 2, "start": 12, "text": "", "continued": True},
                       {"n": 1, "start": 20, "repeat": 1}]}
    show = {"kind": "show", "view": "blocks", "heading": "对比", "pics": [{"store": "captures", "image": "d/a.png"}],
            "blocks": [{"type": "table", "columns": ["名字", "图"], "rows": [["张三", {"pic": 0}]]},
                       {"type": "callout", "tone": "warning", "text": "小心"},
                       {"type": "bars", "bars": [{"label": "甲", "value": 4}, {"label": "乙", "value": 2}]}]}
    edit = {"kind": "edit", "id": "剪好", "title": "剪好", "duration": 600, "kept": 300, "counts": {"停顿": 3}}
    body, images, videos, _ = body_of("做完了", [video, show, edit], vids, cap)
    assert body.startswith("做完了")
    assert "2 个分镜 · 1:15" in body and "1. `0:00` 走吧" in body and "2. `0:12` 接上一段" in body
    assert "**0:00–0:30** 出发" in body
    assert "| 张三 | （图） |" in body and "> [!WARNING]" in body and "甲　🟩🟩🟩🟩🟩🟩🟩🟩 4" in body
    assert "10:00 → **5:00**" in body
    assert images == [str(vids / "徒步" / "grid.jpg"), str(cap / "d" / "a.png")]
    assert videos == [str(edits / "剪好.mp4")]


def test_telegram_sends_html_buttons_photos_and_handles_presses(monkeypatch, tmp_path):
    calls, uploads = [], []
    monkeypatch.setattr(telegram, "call", lambda m, url, body=None, **kw: calls.append(
        (url.rsplit("/", 1)[1], body)) or {"ok": True})
    monkeypatch.setattr(telegram, "multipart", lambda url, fields, files, **kw: uploads.append(
        (url.rsplit("/", 1)[1], fields, [f[0] for f in files])) or {"ok": True})
    pics = []
    for i in range(3):
        p = tmp_path / f"{i}.jpg"
        p.write_bytes(b"x")
        pics.append(str(p))
    big = tmp_path / "v" / "big.mp4"
    big.parent.mkdir()
    big.write_bytes(b"x" * ((1 << 20) + 1))
    (big.parent / "cover.jpg").write_bytes(b"c")
    monkeypatch.setattr(telegram, "VIDEO_MAX", 1 << 20)  # 超过上限：发封面 + 说明
    bot = telegram.TelegramBot("1:abc", "42")
    bot.send(Notice("ask", "助手问你", body="要 **哪种**？", images=tuple(pics), videos=(str(big),),
                    buttons=(Button("1. 视频分析", "1"), Button("2. 只下载", "2"))))
    method, msg = calls[0]
    assert method == "sendMessage" and msg["parse_mode"] == "HTML" and "<b>哪种</b>" in msg["text"]
    assert msg["reply_markup"]["inline_keyboard"] == [[{"text": "1. 视频分析", "callback_data": "1"}],
                                                      [{"text": "2. 只下载", "callback_data": "2"}]]
    assert uploads[0][0] == "sendMediaGroup" and uploads[0][2] == ["p0", "p1", "p2"]
    assert len(json.loads(uploads[0][1]["media"])) == 3
    assert uploads[1][0] == "sendPhoto" and "超过 Telegram 的" in uploads[1][1]["caption"]

    heard = []
    bot._on_message = heard.append
    calls.clear()
    bot._pressed({"id": "q", "data": "2", "message": {"message_id": 5, "chat": {"id": 42}, "reply_markup": {
        "inline_keyboard": [[{"text": "1. 视频分析", "callback_data": "1"}], [{"text": "2. 只下载", "callback_data": "2"}]]}}})
    assert [c[0] for c in calls] == ["answerCallbackQuery", "editMessageReplyMarkup"]
    assert calls[1][1]["reply_markup"]["inline_keyboard"][0][0]["text"] == "✓ 2. 只下载"
    assert heard == [Inbound("2", "42")]


def test_images_go_where_they_sit_on_the_card(tmp_path):
    """网格图在标题后、分镜清单前；聊天软件里按这个先后一条条发。"""
    from cyber_worker.infra.notify.render import TELEGRAM, sequence
    vids = tmp_path / "v"
    (vids / "徒步 一日").mkdir(parents=True)
    (vids / "徒步 一日" / "grid.jpg").write_bytes(b"j")
    card = {"kind": "video", "title": "徒步", "seconds": 75, "grids": ["徒步 一日/grid.jpg"],
            "summary": {"overall": "爬山"}, "shots": [{"n": 1, "start": 0, "text": "走吧"}]}
    body, images, _, _ = body_of("好了", [card], vids, tmp_path)
    grid = str(vids / "徒步 一日" / "grid.jpg")
    assert body.index("分镜和文字稿") < body.index(f"![](<{grid}>)") < body.index("爬山")
    seq = sequence(Notice("end", "做完了", body=body, images=tuple(images)), TELEGRAM)
    assert [k for k, _ in seq] == ["text", "images", "text"]  # 不重复发、图在中间
    assert seq[1][1] == [grid] and "爬山" in seq[2][1] and "![](" not in seq[0][1] + seq[2][1]


def test_photos_sent_to_the_bot_reach_the_assistant(monkeypatch, tmp_path):
    """Telegram 里发来的图：下载、存进图片库，截图编号跟在那句话后面交给助手。"""
    from cyber_worker.automation.agent.loop import tasky
    monkeypatch.setattr(telegram, "call", lambda m, url, body=None, **kw: {"ok": True, "result": {"file_path": "photos/a.jpg"}})
    monkeypatch.setattr(telegram, "fetch", lambda url, limit=0: b"jpgdata")
    bot = telegram.TelegramBot("1:abc", "42")
    kept = []
    bot.keep_image = lambda data, ext: kept.append((data, ext)) or "2026-12-11/0123456789abcdef.jpg"
    heard = []
    bot._on_message = heard.append
    bot._heard("这是啥", "42", bot._images({"photo": [{"file_id": "s"}, {"file_id": "big"}]}))
    assert kept == [(b"jpgdata", ".jpg")]
    assert heard == [Inbound("这是啥", "42", ("2026-12-11/0123456789abcdef.jpg",))]
    said, came = [], []
    n = Notifier(say=lambda t: (said.append(t) or "r1", False), came_from=lambda t, src: came.append((t, src)))
    chan = _Chan()
    n.put(Bot("b", "赛博打工人", chan, {"done"}, source="Telegram"))  # 你起的名字不当来源
    n.heard("b", Inbound("", "c", ("2026-12-11/0123456789abcdef.jpg",)))
    assert _wait(lambda: said == ["看看这张图（附图：截图编号 2026-12-11/0123456789abcdef.jpg）"])
    assert came == [(said[0], "Telegram")]  # 页面上标「来自 Telegram」
    time.sleep(0.2)  # 回不回那一句在 say 之后
    assert not chan.replies and not chan.sent  # 不先回「收到」：看完图的回答就是回复
    assert tasky(said[0])  # 带图的不走闲聊那一路（那一路看不了图）


def test_webhook_url_with_chinese_is_encoded():
    from cyber_worker.infra.notify.http import as_uri
    assert as_uri("http://127.0.0.1:9/删除测试?a=中&b=%20x") == "http://127.0.0.1:9/%E5%88%A0%E9%99%A4%E6%B5%8B%E8%AF%95?a=%E4%B8%AD&b=%20x"
    assert as_uri("https://a.com/x?y=1") == "https://a.com/x?y=1"


def test_list_item_quote_and_more_line_stay_apart():
    from cyber_worker.engine import markup as mk
    from cyber_worker.infra.notify.render import TELEGRAM
    got = mk.parse("- **三** 说明\n   > 原话\n- 四\n\n……还有 3 条")
    assert got[0].items[0].text == "**三** 说明" and got[0].items[0].quote == "原话"
    assert "<blockquote>原话</blockquote>" in "\n".join(TELEGRAM.render("- 三\n   > 原话"))
    assert len(got[0].items) == 2 and "还有 3 条" not in got[0].items[-1].text


def test_telegram_short_text_after_pictures_becomes_their_caption(tmp_path):
    from cyber_worker.infra.notify import telegram
    pic = tmp_path / "a.jpg"
    pic.write_bytes(b"\xff\xd8\xff" + b"0" * 50)
    sent = []
    bot = telegram.TelegramBot("1:t", "1")
    bot._photos = lambda target, paths, caption="": sent.append(("photos", caption))
    bot._text = lambda target, chunk, buttons=(): sent.append(("text", chunk))
    bot._send_to("1", Notice("done", "", body=f"前面\n\n![](<{pic}>)\n\n**三张图**"))
    assert sent == [("text", "前面"), ("photos", "<b>三张图</b>")]


def test_picture_alone_is_not_work_until_it_acts():
    from cyber_worker.automation.agent.loop import LOOKING, looks_only
    assert looks_only("看看这张图（附图：截图编号 2026-12-11/x.jpg）")
    assert not looks_only("用计算器算一下 1+1")
    assert "see_image" in LOOKING and "click" not in LOOKING


def test_telegram_layout_is_tight_under_titles_and_around_quotes():
    from cyber_worker.infra.notify.render import TELEGRAM
    got = TELEGRAM.render("### 标题\n\n内容\n\n**李四** · 1小时前\n\n> 原话\n\n好啊\n\n下一段", "推送")
    assert got == ["<b>推送</b>\n\n<b>标题</b>\n内容\n\n<b>李四</b> · 1小时前\n<blockquote>原话</blockquote>\n好啊\n\n下一段"]


def test_telegram_words_after_a_list_have_a_blank_line_above_them():
    from cyber_worker.infra.notify.render import TELEGRAM
    assert TELEGRAM.render("- 一\n- 二\n\n回「撤销」就改回去\n\n另一段") == ["• 一\n• 二\n\n回「撤销」就改回去\n\n另一段"]


def test_telegram_words_leading_into_a_list_stay_with_it():
    """「理由：」和它引出的列表是一件事，挨着；列表后面另起的话空一行。"""
    got = render.TELEGRAM.render("前五名：\n\n1. 甲\n2. 乙\n\n**理由：**\n\n- 近\n\n就这些")
    assert got == ["前五名：\n① 甲\n② 乙\n\n<b>理由：</b>\n• 近\n\n就这些"]


def test_a_new_line_inside_a_list_item_stays_a_new_line():
    text = "- 方案1：38 分钟，¥3\n  步行 2 分钟 → 1 号线\n- **方案2**：33 分钟\n  骑车到"
    assert render.TELEGRAM.render(text) == [
        "• 方案1：38 分钟，¥3\n   步行 2 分钟 → 1 号线\n• <b>方案2</b>\n   33 分钟\n   骑车到"]
    assert render.DISCORD.render(text)[0].startswith("- 方案1：38 分钟，¥3\n   步行 2 分钟")


def test_telegram_small_title_after_a_list_keeps_its_space():
    from cyber_worker.infra.notify.render import TELEGRAM
    assert TELEGRAM.render("- 一\n\n**分镜清单**\n\n> 1. 甲") == ["• 一\n\n<b>分镜清单</b>\n<blockquote>① 甲</blockquote>"]


def test_working_goes_only_to_the_chat_that_sent_the_task():
    n = Notifier(say=lambda t: ("r2", False))
    ch, other = _Chan(), _Chan()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.put(Bot("o", "飞书", other, {"done", "working"}))
    n.event("working", {"run_id": "r0", "title": "不是聊天软件派的"})
    n.heard("b", Inbound("帮我算 12×34（附图：截图编号 2026-12-11/0123456789abcdef.jpg）", "c"))
    n.event("working", {"run_id": "r2", "title": "算 12×34（附图：截图编号 2026-12-11/0123456789abcdef.jpg）"})
    assert _wait(lambda: ch.replies)
    time.sleep(0.05)
    assert [r[1].text for r in ch.replies] == ["开始做：算 12×34"]
    assert not other.replies and not other.sent and not ch.sent


class _Editable(_Chan):
    EDITS = True

    def __init__(self):
        super().__init__()
        self.log = []

    def post_status(self, target, text):
        self.log.append(("post", text))
        return "m1"

    def edit_status(self, target, handle, text):
        self.log.append(("edit", text))

    def finish_status(self, target, handle, notice):
        self.log.append(("finish", notice.text))


def _shown(ch):
    """状态消息先后显示过的字（去掉跳动的点，连着一样的只算一次）。"""
    out = []
    for kind, text in ch.log:
        text = text.rstrip(".") if kind != "finish" else text
        if not out or out[-1] != (kind if kind == "finish" else "status", text):
            out.append((kind if kind == "finish" else "status", text))
    return out


def test_status_message_follows_the_work_and_turns_into_the_result(monkeypatch):
    from cyber_worker.engine import notify
    monkeypatch.setattr(notify, "DOT_GAP", 0.1)
    n = Notifier(say=lambda t: ("r3", False))
    ch = _Editable()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("帮我算 12×34", "c"))
    assert _wait(lambda: ch.log[:1] == [("post", "🤔 思考中.")])  # 一收到就是「思考中」，不先回「收到」
    assert _wait(lambda: ("edit", "🤔 思考中..") in ch.log and ("edit", "🤔 思考中...") in ch.log)  # 点在跳
    n.event("working", {"run_id": "r3", "title": "用计算器算 12×34", "goal": "用计算器算 12×34", "short": ""})
    assert _wait(lambda: _shown(ch)[-1] == ("status", "📝 规划中"))  # 还没有短标题：不放长目标
    n.event("status", {"run_id": "r3", "phase": "plan", "goal": "用计算器算 12×34", "short": "算算术"})
    assert _wait(lambda: _shown(ch)[-1] == ("status", "📝 规划中：算算术"))  # 只放短标题
    assert next(t for _, t in ch.log if t.startswith("📝 规划中：")) == "📝 规划中：算算术."  # 换了字：点从一个重新数
    n.event("status", {"run_id": "r3", "phase": "think"})
    n.event("status", {"run_id": "r3", "phase": "act", "text": "打开计算器"})  # 两下之间变了几次：只改成最新的这句
    assert _wait(lambda: _shown(ch)[-1] == ("status", "🖱️ 操作中：打开计算器"))
    assert ("status", "🤔 思考中") not in _shown(ch)[2:]
    n.event("end", {"run_id": "r3", "text": "12×34 = 408"})
    assert _wait(lambda: ch.log[-1] == ("finish", "12×34 = 408"))
    time.sleep(0.25)
    assert ch.log[-1] == ("finish", "12×34 = 408") and not ch.replies  # 换成结果，不另发；之后点不再跳


def test_dots_rest_when_the_platform_refuses_an_edit(monkeypatch):
    from cyber_worker.engine import notify
    monkeypatch.setattr(notify, "DOT_GAP", 0.05)
    monkeypatch.setattr(notify, "DOT_BACKOFF", 60)
    errors = []
    n = Notifier(say=lambda t: ("r9", False), on_error=lambda b, e: errors.append(e))
    ch = _Editable()

    def refuse(target, handle, text):
        ch.log.append(("edit", text))
        raise RuntimeError("Too Many Requests")
    ch.edit_status = refuse
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("你好", "c"))
    assert _wait(lambda: len(ch.log) == 2)
    time.sleep(0.3)
    assert len(ch.log) == 2 and not errors  # 被拒一次就先停，不算渠道出错


def test_dots_wait_as_long_as_the_platform_says(monkeypatch):
    from cyber_worker.engine import notify
    from cyber_worker.engine.ports.notify import RateLimited
    monkeypatch.setattr(notify, "DOT_GAP", 0.05)
    monkeypatch.setattr(notify, "DOT_TICK", 0.02)
    n = Notifier(say=lambda t: ("r8", False))
    ch = _Editable()
    hits = []

    def slow(target, handle, text):
        hits.append(time.monotonic())
        if len(hits) == 1:
            raise RateLimited("太勤", retry_after=0.4)
    ch.edit_status = slow
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("你好", "c"))
    assert _wait(lambda: len(hits) >= 2)
    assert hits[1] - hits[0] >= 0.4  # 照平台说的等够了才改下一下


def test_telegram_groups_get_a_slower_status_than_private_chats():
    assert telegram.TelegramBot.status_gap("-100123") > telegram.TelegramBot.status_gap("123") >= 1.0


def test_http_429_says_how_long_to_wait():
    from cyber_worker.infra.notify.http import retry_after_of
    assert retry_after_of('{"ok":false,"error_code":429,"parameters":{"retry_after":7}}') == 7
    assert retry_after_of('{"message":"You are being rate limited.","retry_after":1.5}') == 1.5
    assert retry_after_of("", {"Retry-After": "3"}) == 3


def test_small_talk_thinks_then_turns_into_the_answer(monkeypatch):
    n = Notifier(say=lambda t: ("r4", False))
    ch = _Editable()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("你好", "c"))
    n.event("end", {"run_id": "r4", "text": "在呢"})
    assert _wait(lambda: ch.log == [("post", "🤔 思考中."), ("finish", "在呢")])
    assert not ch.replies


def test_plan_line_is_brief_and_waiting_jobs_say_so(monkeypatch):
    from cyber_worker.engine import notify
    monkeypatch.setattr(notify, "DOT_GAP", 0.05)
    assert notify.brief("下载海贼王第一集，分析一下") == "下载海贼王第一集，分析一下"  # 助手概括的目标整句放上
    long = "下载B站视频「英伟达巨变！AI连遭重击！哔哩哔哩一二三四五"
    assert notify.brief(long) == "下载B站视频「英伟达巨变！AI连遭重击！哔哩哔哩一二三…」"  # 截短时括号补上
    n = Notifier(say=lambda t: ("r5", False))
    ch = _Editable()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("下个视频", "c"))
    assert _wait(lambda: ch.log)
    time.sleep(0.1)
    n.event("working", {"run_id": "r5", "title": "【英伟达巨变！AI连遭重击！-哔哩哔哩】", "goal": ""})
    assert _wait(lambda: _shown(ch)[-1] == ("status", "📝 规划中"))  # 还没概括：不把原话截一段放上去
    time.sleep(0.1)
    n.event("status", {"run_id": "r5", "phase": "plan", "title": "x", "goal": "下载英伟达那期B站视频", "short": ""})
    time.sleep(0.2)
    assert _shown(ch)[-1] == ("status", "📝 规划中")  # 只有长目标、没有短标题：还是只写「规划中…」
    n.event("status", {"run_id": "r5", "phase": "plan", "title": "x", "goal": "下载英伟达那期B站视频", "short": "下B站视频"})
    assert _wait(lambda: _shown(ch)[-1] == ("status", "📝 规划中：下B站视频"))
    time.sleep(0.1)
    n.event("status", {"run_id": "r5", "phase": "wait", "text": "下载视频"})
    assert _wait(lambda: _shown(ch)[-1] == ("status", "⏳ 等待中：下载视频"))


def test_uploading_line_follows_each_file_and_goes_away():
    from cyber_worker.infra.notify.base import Uploading

    class Ch:
        EDITS = True

        def __init__(self):
            self.log = []

        def _post_text(self, target, text):
            self.log.append(("post", text))
            return "u1"

        def _edit_text(self, target, handle, text):
            self.log.append(("edit", text))

        def _delete_text(self, target, handle):
            self.log.append(("delete", handle))

    ch = Ch()
    up = Uploading(ch, "c", 2)
    up("/v/海贼王 第1集.mp4")
    up("/v/封面.pdf")
    up.close()
    assert ch.log == [("post", "📤 正在上传 1/2\n海贼王 第1集"),
                      ("edit", "📤 正在上传 2/2\n封面"), ("delete", "u1")]
    quiet = Ch()
    quiet.EDITS = False
    Uploading(quiet, "c", 1)("/v/a.mp4")
    assert not quiet.log


def test_share_short_links_that_land_on_a_big_site_go_to_parse_services(monkeypatch, tmp_path):
    from cyber_worker.automation.media import video_fetch
    monkeypatch.setattr(video_fetch, "final_url", lambda u: "https://www.bilibili.com/video/BV1zCCszwEoq?p=1")
    seen = {}

    class Stop(Exception):
        pass

    def parsed(self, url):
        seen["url"] = url
        raise Stop
    monkeypatch.setattr(video_fetch.Fetcher, "_parsed", parsed)
    monkeypatch.setattr(video_fetch.page_title, "Lookup", lambda url: None)
    f = video_fetch.Fetcher(tmp_path, say=lambda **kw: None)
    try:
        f.fetch("https://bili2233.cn/EVBqYvQ")
    except Stop:
        pass
    assert seen["url"].startswith("https://www.bilibili.com/video/")


def test_episodes_are_sent_in_episode_order():
    from cyber_worker.engine.notify import attachments
    got = attachments(["/v/剧 第03集.mp4", "/v/剧 第10集.mp4", "/v/剧 第02集.mp4", "/v/b.pdf", "/v/a.pdf"], ("/v/剧 第01集.mp4",))
    assert got["videos"] == ("/v/剧 第01集.mp4", "/v/剧 第02集.mp4", "/v/剧 第03集.mp4", "/v/剧 第10集.mp4")
    assert got["files"] == ("/v/a.pdf", "/v/b.pdf")


def test_download_progress_is_a_bar_in_the_status_message(monkeypatch):
    from cyber_worker.engine import notify
    monkeypatch.setattr(notify, "DOT_GAP", 0.05)
    monkeypatch.setattr(notify, "DOT_TICK", 0.02)
    n = Notifier(say=lambda t: ("r6", False))
    ch = _Editable()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("下个视频", "c"))
    assert _wait(lambda: ch.log)
    n.event("status", {"run_id": "r6", "phase": "wait", "text": "下载视频",
                       "progress": {"pct": 45, "text": "24 MB / 53 MB · 还要 12 秒"}})
    assert _wait(lambda: ch.log[-1][1].startswith("⏳ 等待中：下载视频\n"))
    time.sleep(0.2)
    shown = [t for _, t in ch.log if t.startswith("⏳")]
    assert shown[0] == "⏳ 等待中：下载视频\n🟩🟩🟩🟩⬜⬜⬜⬜ 45%\n24 / 53 MB · 还要 12 秒"  # 三行，手机上不折
    assert len(shown) == 1 and "45%" in shown[0]  # 有进度条：不加点，进度没变不白改


def test_upload_progress_goes_into_the_status_message_then_the_answer(monkeypatch, tmp_path):
    from cyber_worker.infra.notify import base

    log = []

    class Ch:
        EDITS = True
        _up = None

        def status_gap(self, target):
            return 0.0

        def _post_text(self, target, text):
            log.append(("post", text))
            return "new"

        def _edit_text(self, target, handle, text):
            log.append(("edit", handle, text))

        def _delete_text(self, target, handle):
            log.append(("delete", handle))

    ch = Ch()
    up = base.Uploading(ch, "c", 2, into="s1")
    up("/v/剧 第01集.mp4")
    assert base.Uploading(ch, "c", 1)("/v/英伟达巨变！AI连遭重击！哔哩哔哩一二三.mp4") is None
    assert log.pop() == ("post", "📤 正在上传\n英伟达巨变！AI连遭重击！哔哩…")
    up.began -= 2
    up.progress(1 << 20, 4 << 20)
    up.close()
    assert log[0] == ("edit", "s1", "📤 正在上传 1/2\n剧 第01集")
    assert log[1][:2] == ("edit", "s1") and log[1][2].endswith("🟩🟩⬜⬜⬜⬜⬜⬜ 25%\n1 / 4 MB · 还要 6 秒")
    assert ("delete", "s1") not in log  # 状态消息之后换成回答，不删
    assert base.uploads_first([("text", "a"), ("images", []), ("videos", ["v"])])[0][0] == "videos"


def test_multipart_reports_bytes_as_it_sends(monkeypatch):
    from cyber_worker.infra.notify import http
    got = []

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake_open(req, timeout=0):
        while req.data.read(8192):
            pass
        return R()
    monkeypatch.setattr(http.urllib.request, "urlopen", fake_open)
    assert http.multipart("https://x/y", {"a": "1"}, [("f", "v.mp4", b"x" * (600 << 10))],
                          progress=lambda s, t: got.append((s, t)))["ok"]
    assert got[-1][0] == got[-1][1] and len(got) >= 3


def test_closing_mid_task_says_so_instead_of_hanging():
    from cyber_worker.engine import notify
    n = Notifier(say=lambda t: ("r7", False))
    ch = _Editable()
    n.put(Bot("b", "Telegram", ch, {"done"}))
    n.heard("b", Inbound("下个视频", "c"))
    assert _wait(lambda: ch.log)
    n.close()
    assert ch.log[-1] == ("edit", notify.CUT_OFF)


def test_upload_cut_by_shutdown_says_so():
    from cyber_worker.infra.notify import base
    log = []

    class Ch(base.TwoWay):
        EDITS = True

        def _post_text(self, target, text):
            return "u1"

        def _edit_text(self, target, handle, text):
            log.append((handle, text))

    ch = Ch("c")
    up = base.Uploading(ch, "c", 1, into="s1")
    up("/v/a.mp4")
    ch.stop()
    assert log[-1] == ("s1", base.CUT_TEXT) and ch._up is None


def test_sending_ignores_status_dots_but_not_real_messages():
    import threading
    gate = threading.Event()

    class Slow(_Chan):
        def reply(self, target, notice):
            gate.wait(2)

    n = Notifier(say=lambda t: ("r", False))
    n.put(Bot("b", "Telegram", Slow(), {"done"}))
    assert not n.sending()
    n._reply("b", "c", "传个视频")
    assert _wait(lambda: n.sending())
    gate.set()
    assert _wait(lambda: not n.sending())


def test_cutting_a_big_video_shows_progress_like_uploads():
    from cyber_worker.infra.notify import base
    log = []

    class Ch(base.TwoWay):
        EDITS = True

        def status_gap(self, target):
            return 0.0

        def _post_text(self, target, text):
            return "u1"

        def _edit_text(self, target, handle, text):
            log.append(text)

    ch = Ch("c")
    up = base.Uploading(ch, "c", 1, into="s1")
    ch.split_video = lambda p, limit, progress=None: (progress(40, "正在出第 2 段，共 3 段", 65), [])[1]
    big = __import__("tempfile").NamedTemporaryFile(suffix=".mp4", delete=False)
    big.write(b"x" * 100)
    big.close()
    ch._split([big.name], 50, up)
    assert log[0].startswith("✂️ 正在分段\n")
    assert log[1].endswith("🟩🟩🟩⬜⬜⬜⬜⬜ 40%\n正在出第 2 段，共 3 段 · 还要 1 分钟")


def test_split_meter_reports_share_text_and_eta():
    from cyber_worker.automation.media.split_video import Meter
    got = []
    m = Meter(say=lambda **kw: got.append(kw["progress"]))
    m.began -= 10
    m(0.5, "正在出第 1 段，共 2 段", force=True)
    m(0.6, "不到一秒，不报")
    assert got == [{"pct": 50, "text": "正在出第 1 段，共 2 段", "eta": 10}]


def test_background_jobs_share_one_layout():
    from cyber_worker.engine.notify import Notifier as N
    from cyber_worker.engine.notify import _Status
    st = _Status("b", "c", "")
    got = N._status_text(st, {"phase": "wait", "text": "下载视频", "verb": "⬇️ 正在下载", "subject": "玉簟秋 第02集",
                              "count": [2, 3], "progress": {"pct": 40, "text": "21 / 53 MB · 还要 12 秒"}})
    assert got == "⬇️ 正在下载 2/3\n玉簟秋 第02集\n🟩🟩🟩⬜⬜⬜⬜⬜ 40%\n21 / 53 MB · 还要 12 秒"
    one = N._status_text(st, {"phase": "wait", "text": "自动剪辑", "verb": "🎬 正在剪辑", "subject": "玉簟秋 第01集",
                              "count": None, "progress": {"pct": 35, "text": "正在听说的话"}})
    assert one.startswith("🎬 正在剪辑\n玉簟秋 第01集\n")


PICK = {"kind": "pick", "id": "q1", "title": "某个网页", "items": [
    {"url": "a", "width": 1920, "height": 1080, "seconds": 200, "bytes": 12_000_000}, {"url": "b", "seconds": 65}]}


def test_pick_card_reads_like_the_window_and_a_snapped_one_only_says_how_to_reply(tmp_path):
    body = body_of("", [PICK])[0]
    assert "**在「某个网页」里找到 2 个视频**" in body and "1. 视频 1：1080p · 3:20 · 11 MB" in body
    assert "2. 视频 2：1:05" in body and "回序号就行" in body
    shot = tmp_path / "card.png"
    shot.write_bytes(b"png")
    snapped = body_of("", [PICK], snap=lambda c: str(shot))[0]
    assert snapped == f"![](<{shot}>)\n\n回序号就行，可以挑几个，比如「1 3」"


def test_cards_shown_before_a_question_go_in_front_of_it_with_the_models_buttons():
    lead = "### 写好了\n\n![](/x/a.jpg)"
    n = asked("发吗？", [{"title": "现在发"}, {"title": "先不发"}], lead=lead, images=("/x/a.jpg",))
    assert n.body.startswith(lead) and "发吗？" in n.body and [b.reply for b in n.buttons] == ["1", "2"]
    assert n.images == ("/x/a.jpg",) and "a.jpg" not in n.text
    only = asked("", [], lead="**找到 2 个视频**\n\n回序号就行")  # 只有卡片：不再加「直接回复就是回答」
    assert only.body == "**找到 2 个视频**\n\n回序号就行" and not only.buttons


def test_an_interjection_gets_no_ack_only_the_helpers_real_reply_back_in_that_chat():
    n = Notifier(say=lambda t: ("r1", True))
    ch = _Chan()
    n.put(Bot("b", "Telegram", ch, set()))
    n.heard("b", Inbound("顺便把音量调小", "c"))
    time.sleep(0.05)
    assert not ch.replies  # 同窗口：不回「收到」
    n.event("talk", {"run_id": "r1", "you": "窗口里插的另一句", "text": "好"})
    n.event("talk", {"run_id": "r1", "you": "顺便把音量调小", "text": "行，调完接着下"})
    assert _wait(lambda: len(ch.replies) == 1) and "调完接着下" in ch.replies[0][1].whole
    n.event("talk", {"run_id": "r1", "you": "顺便把音量调小", "text": "又一句"})
    time.sleep(0.05)
    assert len(ch.replies) == 1  # 一句插话只回一次


def test_memo_aside_and_reach_go_to_the_last_chat_only_when_you_last_spoke_there():
    n = Notifier(say=lambda t: ("", "answered"), spoken=lambda: "嗯")
    ch = _Chan()
    n.put(Bot("b", "Telegram", ch, set()))
    n.event("reach", {"text": "早呀", "to_chat": True})  # 还没在这里说过话：没地方发
    n.heard("b", Inbound("在吗", "c"))
    assert _wait(lambda: len(ch.replies) == 1)
    n.event("reach", {"text": "早呀", "to_chat": False})  # 最近是在窗口里说的：不发
    n.event("memo", {"changes": [{"op": "update", "content": "住上海", "before": "住北京"}, {"op": "add", "content": "爱吃辣"}],
                     "to_chat": True})
    n.event("aside", {"text": "这条经验要通用吗？", "options": [{"title": "都用"}, {"title": "只这个"}], "to_chat": True})
    n.event("reach", {"text": "今天忙不忙？", "to_chat": True})
    assert _wait(lambda: len(ch.replies) == 4)
    memo, aside, reach = (r[1] for r in ch.replies[1:])
    assert memo.body == "**记忆更新**\n- **改了**：~~住北京~~ → 住上海\n- **记住**：爱吃辣"
    assert [b.reply for b in aside.buttons] == ["1", "2"] and "今天忙不忙" in reach.whole


def test_task_title_is_short_and_never_cut():
    from cyber_worker.engine.planner.checks import TITLE_MAX, task_title
    assert task_title({"task_title": "「发下载的视频」"}) == "发下载的视频"
    assert task_title({"task_title": "下 https://b23.tv/x"}) == "下"
    assert task_title({"task_title": "x" * (TITLE_MAX + 1)}) == ""  # 超长不截半句：当没给
    assert task_title({}) == ""


def test_long_quote_splits_by_platform_limit_and_keeps_numbering():
    import re

    from cyber_worker.infra.notify.render import DISCORD, TELEGRAM
    said = "这一段说的话比较长一点点点点点点点点点点点点"
    body = "**分镜清单**\n\n" + "\n".join(f"> {k}. `0:{k:02d}` {said}" for k in range(1, 121))
    for r in (TELEGRAM, DISCORD):
        msgs = r.render(body)
        assert len(msgs) > 1 and all(len(m) <= r.limit for m in msgs)
        assert "…" not in "".join(msgs)
    tg = TELEGRAM.render(body)
    assert all("<blockquote" in m for m in tg[1:])  # 拆开后每段还是折叠引用
    nums = [int(x) for m in DISCORD.render(body) for x in re.findall(r"(?m)^>\s*(\d+)\. ", m)]
    assert nums == list(range(1, 121))  # 拆开的编号接着数


def test_the_time_taken_always_has_a_blank_line_above_it():
    """列表、引用、小标题结尾的回答下面，收尾的话会贴上去；用时不是正文，一律空一行。"""
    ends = ("查到了。", "- 甲\n- 乙", "1. 甲\n2. 乙", "结果\n\n> 引文", "| 名 | 价 |\n|---|---|\n| 甲 | 3 |", "内容\n\n**小结**")
    for end in ends:
        said = render.TELEGRAM.render(f"{end}\n\n用时 7 分 45 秒", "做完了：某事")[-1]
        assert said.endswith("\n\n用时 7 分 45 秒"), end
    assert render.TELEGRAM.render("- 甲\n- 乙\n\n就这些")[-1].endswith("乙\n\n就这些")


def test_the_time_taken_is_written_like_in_the_window():
    said = [took_line(s) for s in (12.4, 465, 120, 3900)]
    assert said == ["用时 12 秒", "用时 7 分 45 秒", "用时 2 分钟", "用时 1 小时 5 分钟"]
    assert all(is_took_line(took_line(s)) for s in (0, 12.4, 465, 120, 3900, 3725))
    assert not is_took_line("用时 3 分钟的那条路最快")


def test_a_picture_telegram_would_refuse_goes_as_a_file_and_the_words_still_arrive(monkeypatch, tmp_path):
    from PIL import Image
    tall, fine = tmp_path / "tall.png", tmp_path / "fine.png"
    Image.new("RGB", (100, 2200)).save(tall)
    Image.new("RGB", (100, 200)).save(fine)
    assert not telegram.as_photo(str(tall)) and telegram.as_photo(str(fine))
    sent = []

    def upload(url, fields, files, **kw):
        sent.append((url.rsplit("/", 1)[1], files[0][1]))
        if url.endswith("sendPhoto"):
            raise NotifyError("没传上去（400）")
        return {"ok": True, "result": {"message_id": 1}}
    monkeypatch.setattr(telegram, "multipart", upload)
    monkeypatch.setattr(telegram, "call",
                        lambda m, url, body=None, **kw: sent.append((url.rsplit("/", 1)[1], body.get("text"))) or {"ok": True})
    monkeypatch.setattr(render.time, "sleep", lambda s: None)
    bot = telegram.TelegramBot("1:a", "42")
    bot.send(Notice("done", "", "x", body=f"![](<{tall}>)"))
    assert sent == [("sendDocument", "tall.png")]
    sent.clear()
    with pytest.raises(NotifyError):
        bot.send(Notice("done", "", "x", body=f"![](<{fine}>)\n\n说明"))
    assert sent[0] == ("sendPhoto", "fine.png") and ("sendMessage", "说明") in sent


def test_a_yes_or_no_question_gets_two_buttons_only_where_buttons_are_drawn():
    yes = ("点「同意」才能进主页面查车。要同意吗？", "才能进 App。点吗？", "点「同意并继续」才能进，点不点？",
           "会申请存储这些权限。点一下？",
           "点「同意并进入」就代表你接受（查词记录），我帮你点一下？", "点「同意并继续」才能进主页面看热榜，要我帮你点吗？")
    no = ("窗口标题上写的什么名字？我按名字搬过来", "弄好了跟我说",
          "你要的是这个吗？", "发给张三还是李四？", "要几张？", "你在成都吗？", "是不是这个？")
    for q in yes:
        assert [(b.label, b.reply) for b in asked(q, []).buttons] == [("好", "好"), ("不用", "不用")], q
    for q in no:
        assert not asked(q, []).buttons, q
    notice = asked(yes[0], [])
    sent = []
    bot = telegram.TelegramBot("1:a", "42")
    bot._edit_or_plain = lambda method, msg, chunk: sent.append(msg)
    bot._text("42", "要同意吗？", notice.buttons)
    assert [[b["text"] for b in row] for row in sent[0]["reply_markup"]["inline_keyboard"]] == [["好", "不用"]]
    assert render.DISCORD.buttons_text(notice.buttons) == "" and "回「" not in notice.markdown
    assert [b.label for b in asked("要登录吗？", [{"title": "扫码"}, {"title": "不登了"}]).buttons] == ["1. 扫码", "2. 不登了"]
