"""分享：平台表、直接下令就直接发、分享窗口交过来的停在发布前等用户点。"""

import json
import threading
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.context import TaskState, Turn
from cyber_worker.automation.agent.tools import post, publish
from cyber_worker.engine.planner.situation import Decision
from cyber_worker.engine.review import Review, card_of, headline, instruction, meta_of
from cyber_worker.engine.voice import platforms
from cyber_worker.engine.voice.compose import Composed
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue

CARD = {"id": 3, "platform": "抖音", "title": "一句话查比分", "text": "我就说了一句，它自己去搜了", "tags": [], "media": []}


def test_platforms_offered_match_what_is_shared():
    assert [platforms.SHORT.get(p.name, p.name) for p in platforms.shareable("video")] == [
        "抖音", "小红书", "B站", "朋友圈", "快手", "微博", "YouTube", "X"]
    assert [platforms.SHORT.get(p.name, p.name) for p in platforms.shareable("image")] == [
        "朋友圈", "抖音", "小红书", "快手", "微博", "X"]
    assert all(p.url or p.app for p in platforms.shareable("video"))


@pytest.mark.parametrize("said, where, yes", [
    ("把刚才那个视频发到抖音", "抖音", True), ("发个朋友圈，说今天好累", "朋友圈", True), ("分享到B站", "哔哩哔哩", True),
    ("帮我写个小红书文案，我先看看", "小红书", False), ("把这个视频发到抖音", "小红书", False), ("先不发抖音", "抖音", False)])
def test_a_direct_order_names_the_platform_and_says_send(said, where, yes):
    assert platforms.ordered(said, where) is yes


def queue(status=None):
    started = []
    r = Review(SqliteReviewQueue(connect(":memory:")), lambda t, **kw: started.append((t, kw)) or "r1", lambda: None,
               status_of=lambda run_id: status)
    return r, started


def shared(r, **more):
    return r.add(app="抖音", to="我", draft="它自己去搜了", meta={
        "occasion": "post", "platform": "抖音", "title": "一句话", "media": [{"kind": "video", "path": "/p/a.mp4"}], **more})


def test_a_shared_video_goes_straight_to_the_upload_page_and_holds_before_publishing():
    r, started = queue({"status": "done", "publish": "no"})
    i = shared(r, confirm=True)
    r.tick()
    text, kw = started[0]
    assert "https://creator.douyin.com/creator-micro/content/upload" in text and "先把文件和字都填好" in text
    assert kw["one_off"] and kw["post"]["id"] == i and kw["shown"] == "把这个视频分享到抖音"
    r.tick()  # 用户点了「先不发」：回到待处理，不算发出去；之后在审核里确认就直接发
    item = r.queue.get(i)
    assert item.status == "pending" and "confirm" not in meta_of(item) and "先把文件" not in instruction(item)


def test_a_shared_video_counts_as_sent_only_after_publish_was_pressed():
    r, _ = queue({"status": "done", "publish": "ok"})
    i = shared(r, confirm=True)
    r.tick()
    r.tick()
    assert r.queue.get(i).status == "sent"


def test_a_direct_order_is_sent_by_the_task_that_wrote_it():
    r, started = queue({"status": "running"})
    i = shared(r, direct="run9")
    r.tick()
    assert (r.queue.get(i).status, r.queue.get(i).run_id) == ("sending", "run9") and not started


def test_headline_never_shows_file_paths():
    r, _ = queue()
    assert headline(r.queue.get(shared(r))) == "把这个视频分享到抖音"


def run_(**kw):
    return SimpleNamespace(**{"publish": publish.HOLD, "filled": False, "unfilled": False, "staged": False,
                              "post": CARD, "choices": [], **kw})


SEEN = (("e1", "发布视频"), ("e2", "发布"), ("e3", "定时发布"), ("e4", "标题"))


def test_publishing_is_held_back_only_after_the_page_is_filled():
    run = run_()
    nav = Decision("", "click", {"target": "e1"})
    assert publish.gate(run, nav, SEEN) is nav  # 还没填：这是去上传页的入口
    publish.gate(run, Decision("", "choose_file", {"path": "/p/a.mp4"}), SEEN)
    asked = publish.gate(run, Decision("", "click", {"target": "e2"}), SEEN)
    assert asked.tool == "ask_user" and asked.args["options"][0]["publish"] == CARD
    other = Decision("", "click", {"target": "e4"})
    assert publish.gate(run, other, SEEN) is other


@pytest.mark.parametrize("d", [
    Decision("", "click_look", {"look": "页面最底下存草稿旁边那个红色的发布按钮，圆角的，比较大"}),
    Decision("", "press_key", {"key": "cmd+enter"}), Decision("", "finish", {"result": "发好了"}),
    Decision("", "ask_user", {"question": "都填好了，要发布吗？", "options": []})])
def test_every_way_to_publish_asks_first(d):
    assert publish.gate(run_(filled=True), d, SEEN).args["question"] == publish.QUESTION


def test_a_batch_stops_right_before_publishing():
    batch = [{"tool": "type", "args": {"target": "e4", "text": "一句话查比分"}}, {"tool": "click", "args": {"target": "e2"}}]
    run = run_()
    got = publish.gate(run, Decision("", "steps", {"list": batch}), SEEN)
    assert got.args["list"] == batch[:1] and run.filled


def test_login_questions_and_confirmed_runs_pass():
    login = Decision("", "ask_user", {"question": "发布要先登录", "options": [{"title": "我来操作", "takeover": True}]})
    assert publish.gate(run_(filled=True), login, SEEN) is login
    press = Decision("", "click", {"target": "e2"})
    assert publish.gate(run_(filled=True, publish=publish.OK), press, SEEN) is press
    assert publish.gate(run_(filled=True, publish=""), press, SEEN) is press


@pytest.mark.parametrize("reply, state, ended", [("发布", "ok", False), ("先不发", "no", True), (None, "late", True),
                                                 ("标题改短一点", "hold", False)])
def test_the_answer_decides(reply, state, ended):
    run = run_(filled=True)
    rt = SimpleNamespace(_wait_answer=lambda *a, **k: reply, _lock=threading.Lock(), version=0)
    c = Turn(run, publish.ask(CARD), TaskState({}, threading.Event(), []), ())
    publish.settle(rt, c)
    assert run.publish == state and (c.result is not None) is ended


class _Rt:
    capture_dir = video_dir = None

    def __init__(self):
        self._lock, self.added = threading.Lock(), []
        self.compose = lambda brief, images: Composed("今天好累")

    def _review(self, **kw):
        self.added.append(kw)
        return 7


def _write(text, unattended=False, **args):
    run = SimpleNamespace(id="run9", text=text, said=[], cards=[], feed=[], unattended=unattended, one_off=False)
    c = Turn(run, Decision("", "to_review", {"occasion": "moments", "platform": "朋友圈", "gist": "累", "direct": True, **args}),
             TaskState({}, threading.Event(), []), ())
    rt = _Rt()
    post.handle(rt, c)
    return rt, run, c


def test_ordered_in_the_chat_means_written_and_sent_without_asking():
    rt, run, c = _write("发个朋友圈说今天好累")
    assert c.redo is None and c.result is None and run.one_off and run.cards[0]["direct"]
    assert rt.added[0]["meta"]["direct"] == "run9" and "打开微信" in c.task.done[-1] and "今天好累" in c.task.done[-1]


def test_scheduled_or_unordered_posts_still_ask():
    assert _write("发个朋友圈说今天好累", unattended=True)[2].redo.tool == "ask_user"
    assert _write("帮我想想朋友圈怎么写，先看看")[2].redo.tool == "ask_user"


def test_ordered_for_a_time_is_queued():
    rt, _, c = _write("今晚八点发个朋友圈说今天好累", at="23:59")
    assert c.result and rt.added[0]["meta"]["at"].endswith("23:59:00")
    assert json.dumps(rt.added[0]["meta"])


def test_sharing_what_the_assistant_did_may_mention_it():
    from cyber_worker.engine.tone.generator import Persona
    from cyber_worker.engine.voice.compose import Brief, Media, problem
    got = {"text": "让AI助手查了三部剧，它自己翻网页去了", "title": "躺着追剧"}
    media = (Media("video", "/a.mp4"),)
    assert "不能提 AI" in problem(got, Persona(), Brief("post", "x", "小红书", media=media))
    assert problem(got, Persona(), Brief("post", "x", "小红书", media=media, about_ai=True)) == ""


PHONE_LABEL = "手机（练习机）"
CLIP = [{"kind": "video", "path": "/p/a.mp4"}]


def _item(platform, occasion="post", **meta):
    from cyber_worker.engine.ports.review import ReviewItem
    return ReviewItem(1, "", "assistant", platform, "我", "海风吹了一下午",
                      meta=json.dumps({"occasion": occasion, "platform": platform, "media": CLIP, **meta}))


def test_web_first_and_the_phone_only_where_there_is_no_web_page():
    web = instruction(_item("抖音"), PHONE_LABEL)
    assert "creator.douyin.com" in web and "to_tablet" not in web and f"要不要改用「{PHONE_LABEL}」发" in web
    moments = instruction(_item("微信朋友圈", "moments"), PHONE_LABEL)
    assert "to_tablet" in moments and "打开微信" in moments and "creator" not in moments
    assert "to_tablet" not in instruction(_item("微信朋友圈", "moments"))  # 没接手机：电脑版微信
    installed = instruction(_item("抖音"), PHONE_LABEL, {"com.ss.android.ugc.aweme"})  # 手机上装了：先用 App
    assert "to_tablet" in installed and "打开抖音" in installed and "creator.douyin.com" not in installed
    assert "creator.douyin.com" in instruction(_item("抖音"), PHONE_LABEL, {"com.tencent.mm"})
    assert "creator.douyin.com" in instruction(_item("抖音", via="computer"), PHONE_LABEL, {"com.ss.android.ugc.aweme"})
    channels = instruction(_item("视频号"), PHONE_LABEL, {"com.tencent.mm"})
    assert "打开微信" in channels and "视频号发作品" in channels
    named = instruction(_item("抖音", via="phone"), PHONE_LABEL)
    assert "to_tablet" in named and "打开抖音" in named and "creator.douyin.com" not in named


def test_the_upload_page_tells_how_to_log_in():
    got = instruction(_item("小红书"))
    assert "qr: true" in got and "先不发" in got and "发之前要先登录小红书" in got and "接上手机" in got


def test_a_post_meant_for_the_phone_never_goes_out_elsewhere_when_it_is_unplugged():
    r, started = queue()
    i = shared(r, confirm=True, via="phone")
    r.tick()
    assert r.queue.get(i).status == "failed" and "没接手机" in r.queue.get(i).result and not started


def test_a_run_that_failed_before_publishing_goes_back_to_review():
    r, _ = queue({"status": "failed", "publish": "hold"})
    i = shared(r, confirm=True)
    r.tick()
    r.tick()
    assert r.queue.get(i).status == "pending"


def test_only_the_users_own_words_pick_the_phone():
    assert _write("用手机发个朋友圈说今天好累", via="phone")[2].task.done[-1].startswith("to_review 没成：电脑上没接手机")
    assert "via" not in _write("发个朋友圈说今天好累", via="phone")[0].added[0]["meta"]


def test_on_the_phone_the_final_button_is_held_back_but_not_the_way_in():
    seen = (("e1", "发布"), ("e2", "下一步"), ("e3", "发表"))
    run = run_(staged=True)
    way_in = Decision("", "click", {"target": "e1"})
    assert publish.gate(run, way_in, seen) is way_in  # 底部导航的「发布」是入口
    assert publish.gate(run, Decision("", "click", {"target": "e3"}), seen).tool == "ask_user"  # 只发图、没打字也拦
    publish.gate(run, Decision("", "click", {"target": "e2"}), seen)
    assert publish.gate(run, way_in, seen).tool == "ask_user"  # 选好了往下走以后，就是真要发了


def test_asking_to_switch_to_the_phone_is_a_real_question():
    swap = Decision("", "ask_user", {
        "question": "网页上发不了，要不要改用手机发布？", "options": [{"title": "用手机发"}, {"title": "先不发"}]})
    assert publish.gate(run_(filled=True), swap, SEEN) is swap


def test_the_chosen_device_then_the_phone_is_used_for_posting(monkeypatch):
    from cyber_worker.automation.io.android import adb
    monkeypatch.setattr(adb, "connected_devices", lambda: [("a", "平板", "甲"), ("b", "手机", "乙")])
    monkeypatch.setattr(adb, "_CHOSEN", "")
    assert "乙" in adb.publishing_device()
    monkeypatch.setattr(adb, "_CHOSEN", "a")
    assert "甲" in adb.publishing_device()
    monkeypatch.setattr(adb, "connected_devices", lambda: [])
    assert adb.publishing_device() == ""


def test_declining_is_noted_on_the_item_but_silence_is_not():
    for publish_state, noted in (("no", True), ("late", False), ("hold", False)):
        r, _ = queue({"status": "done", "publish": publish_state})
        i = shared(r, confirm=True)
        r.tick()
        r.tick()
        assert r.queue.get(i).status == "pending" and bool(meta_of(r.queue.get(i)).get("put_off")) is noted


def test_choosing_not_yet_in_the_chat_is_noted_on_the_item():
    from cyber_worker.automation.agent.tools.control import _do_ask_user
    noted = []
    rt = SimpleNamespace(_wait_answer=lambda *a, **k: "先不发", _unread=lambda run: False, put_off=noted.append,
                         _picked=lambda run, q, o, reply, about: reply)
    run = SimpleNamespace(text="发个小红书", steps=[])
    c = Turn(run, Decision("", "ask_user", {"question": "发吗？", "options": post.options("小红书", item_id=32)}),
             TaskState({}, threading.Event(), []), ())
    _do_ask_user(rt, c)
    assert noted == [32]


def test_sending_a_reviewed_item_never_writes_another_one():
    from cyber_worker.automation.agent.tools.control import _do_to_review
    rt = _Rt()
    run = SimpleNamespace(id="r", text="打开小红书…", said=[], cards=[], review_item=31, one_off=True)
    c = Turn(run, Decision("", "to_review", {"occasion": "post", "platform": "小红书", "gist": "x"}),
             TaskState({}, threading.Event(), []), ())
    _do_to_review(rt, c)
    assert not rt.added and not run.cards and "第 31 条" in c.task.done[-1] and c.redo is None


def test_the_programs_instruction_is_not_the_users_words():
    from cyber_worker.automation.agent.loop import own_words
    assert own_words(SimpleNamespace(text="打开小红书…", said=[], review_item=31)) == []
    assert own_words(SimpleNamespace(text="打开小红书…", said=["打开小红书…", "标题短点"], review_item=31)) == ["标题短点"]
    assert own_words(SimpleNamespace(text="发个朋友圈", said=[], review_item=0)) == ["发个朋友圈"]


def test_a_change_asked_before_publishing_goes_back_into_the_item():
    r, _ = queue({"status": "running", "publish": "hold"})
    i = shared(r, confirm=True)
    r.tick()
    assert r.queue.get(i).status == "sending"
    r.edit(i, title="短标题")  # 正往平台上填、还没点发布：能改
    assert meta_of(r.queue.get(i))["title"] == "短标题"
    run = run_(filled=True, post={"id": i, "title": "一句话"}, revise={"id": i, "title": "一句话"})
    assert "review.edit" in publish.unsaved(run) and not publish.unsaved(run)  # 只提醒一次
    assert not publish.unsaved(run_(post={"id": i, "title": "短标题"}, revise={"id": i, "title": "一句话"}))


def test_the_card_shows_what_you_asked_not_the_words_for_the_model():
    from cyber_worker.automation.live import Run
    run = Run("r", "用手机来发：先用 to_tablet 把图放进相册", shown="把这张图分享到朋友圈")
    run.task = True
    assert run.snapshot()["objective"] == "把这张图分享到朋友圈"


def test_the_chat_never_shows_the_instruction_written_for_the_assistant():
    r, started = queue()
    r.approve(shared(r))
    r.tick()
    assert started[0][1]["shown"] == "把这个视频分享到抖音"
    r, started = queue()
    r.approve(r.add(app="微信", to="张三", draft="好的", said="几点到"))
    r.tick()
    assert started[0][1]["shown"] == "给「张三」发：好的"


def test_an_incomplete_text_is_never_published():
    """长文字没放完整就要按发布：先问用户，已经确认过的那条也一样；放好以后照常。"""
    from cyber_worker.automation.agent.state import Run
    from cyber_worker.automation.agent.tools import publish
    from cyber_worker.engine.planner.situation import Decision
    run, seen = Run("r1", "发帖"), {"e1": "发布", "e2": "暂存离开"}
    run.unfilled = True
    press = Decision("", "click", {"target": "e1"})
    assert publish.gate(run, press, seen).args["question"] == publish.INCOMPLETE
    batch = Decision("", "steps", {"list": [{"tool": "click", "args": {"target": e}} for e in ("e2", "e1")]})
    assert len(publish.gate(run, batch, seen).args["list"]) == 1
    run.unfilled = False
    assert publish.gate(run, press, seen) is press


def test_a_post_not_on_the_screen_is_checked_before_saying_it_is_out():
    from cyber_worker.automation.agent.guards.finish import not_seen_posted, posted_on_screen
    card = {"platform": "微信朋友圈", "title": "", "text": "试一下"}
    feed = ["10条新消息", "罗经理", "今天考科目二，手动挡"]
    run = SimpleNamespace(publish="ok", post=card, ordered=None)
    st = TaskState({}, threading.Event(), [])
    said = "发出去了，列表已经刷出来了"
    assert "核对一眼" in not_seen_posted(run, st, said, feed)
    assert "别说看到了" in not_seen_posted(run, st, said, feed)
    assert not_seen_posted(run, st, said, feed) == ""                      # 每样只退回一次
    assert not_seen_posted(run, TaskState({}, threading.Event(), []), said, [*feed, "试一下"]) == ""
    assert not posted_on_screen(card, ["试一下", "发表", "谁可以看"])       # 还在编辑页：那是填进去的字
    assert posted_on_screen({"title": "周末爬山"}, ["发布成功"])
    assert not_seen_posted(SimpleNamespace(publish="hold", post=card, ordered=None), st, said, feed) == ""


def test_what_the_chat_remembers_of_a_shared_post_is_the_post_not_the_instructions():
    from cyber_worker.automation.agent.state import Run, history_words
    run = Run("r", "用平板发：没登录就先问我怎么登录", shown="把这张图分享到朋友圈",
              post={"platform": "微信朋友圈", "text": "试一下"})
    assert history_words(run) == "把这张图分享到朋友圈（微信朋友圈，正文「试一下」）"
    assert history_words(Run("r", "查天气")) == "查天气"


def test_who_can_see_it_goes_with_the_post_and_only_where_the_platform_lets_you_pick():
    r, started = queue({"status": "running"})
    i = shared(r, confirm=True, audience="仅自己可见")
    r.tick()
    text, kw = started[0]
    assert "谁可以看：仅自己可见" in text and "不要用别的范围发" in text and kw["post"]["audience"] == "仅自己可见"
    assert f"review.edit（id {i}）" in text                                # 中途改口：审核里那条跟着改
    assert card_of(r.edit(i, audience="公开"))["audience"] == "公开"
    assert platforms.find("X").audiences == ()                            # 不能按条选的平台不给选
    for p in platforms.shareable("video"):
        assert not p.audiences or p.audiences[0] == "公开"                 # 平常就是公开


def test_an_audience_the_platform_does_not_have_is_refused(monkeypatch):
    from cyber_worker.engine.voice.compose import Brief, Media
    from cyber_worker.studio.commands import share
    added = []
    monkeypatch.setattr(share, "_brief", lambda ctx, a: (
        Brief("post", "", a["platform"], media=(Media("video", "/p/a.mp4"),)), platforms.find(a["platform"])))
    review = SimpleNamespace(add=lambda **kw: added.append(kw["meta"]) or 1)
    ctx = SimpleNamespace(st=SimpleNamespace(review=review, live=SimpleNamespace(busy=lambda: False)))
    with pytest.raises(ValueError, match="不能选"):
        share.publish(ctx, {"platform": "X", "text": "好", "audience": "仅自己可见"})
    share.publish(ctx, {"platform": "抖音", "text": "好", "audience": "仅自己可见"})
    assert [m["audience"] for m in added] == ["仅自己可见"]


def test_a_downloaded_video_is_written_as_a_repost(tmp_path):
    """下载的视频是别人的：按转发写，说成自己拍的退回去；录像、剪好的照旧。"""
    from fastapi import HTTPException

    from cyber_worker.engine.tone.generator import Persona
    from cyber_worker.engine.voice.compose import Brief, Media, describe, problem
    from cyber_worker.studio.commands import share
    video = tmp_path / "videos" / "海边日落" / "海边日落.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"x")
    st = SimpleNamespace(user_data=tmp_path, live=SimpleNamespace())
    ctx = SimpleNamespace(st=st, request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(studio=st))))
    brief, _ = share._brief(ctx, {"platform": "微博", "source": {"kind": "dl", "id": "海边日落/海边日落.mp4"}})
    assert brief.reposted and not brief.about_ai and brief.gist == "转发这个视频：海边日落"
    assert brief.media[0].path == str(video) and "这个视频是别人的" in describe(Persona(), brief)
    assert "别人的" in problem({"text": "我拍的日落，太美了"}, Persona(), brief)
    assert problem({"text": "这个日落看得人不想说话"}, Persona(), brief) == ""
    own = Brief("post", "分享这个视频：海边日落", "微博", media=(Media("video", str(video)),))
    assert problem({"text": "我拍的日落，太美了"}, Persona(), own) == ""
    with pytest.raises((ValueError, HTTPException)):
        share._brief(ctx, {"platform": "微博", "source": {"kind": "dl", "id": "没有/没有.mp4"}})


def test_small_slips_are_fixed_by_code_and_a_refusal_shows_the_model_its_own_answer():
    from cyber_worker.engine.tone.generator import Persona
    from cyber_worker.engine.voice.compose import Brief, Media, compose

    class Model:
        def __init__(self, *answers):
            self.answers, self.asked = list(answers), []

        def chat(self, messages, **kw):
            self.asked.append(messages)
            return json.dumps(self.answers.pop(0), ensure_ascii=False)
    brief = Brief("post", "转发这个视频：海边日落", "微博", media=(Media("video", "a.mp4"),), reposted=True)
    m = Model({"text": "我拍的日落", "title": ""},
              {"text": "这个日落看得人不想说话", "title": "日落", "tags": ["日落", "很" * 20]})
    got = compose(m, Persona(), brief, deai=False)
    assert (got.text, got.title, got.tags) == ("这个日落看得人不想说话", "", ("日落",))
    assert [x.role for x in m.asked[1][-2:]] == ["assistant", "user"] and "我拍的日落" in m.asked[1][-2].content


def test_an_answer_that_never_stops_is_asked_again():
    from cyber_worker.engine.ports.llm import LLMTooLong
    from cyber_worker.engine.tone.generator import Persona
    from cyber_worker.engine.voice.compose import Brief, Media, compose

    class Runaway:
        asked = 0

        def chat(self, messages, max_tokens=None, **kw):
            assert max_tokens
            self.asked += 1
            if self.asked == 1:
                raise LLMTooLong("停不下来")
            return '{"text": "这个日落看得人不想说话"}'
    brief = Brief("post", "转发这个视频：海边日落", "微博", media=(Media("video", "a.mp4"),), reposted=True)
    assert compose(Runaway(), Persona(), brief, deai=False).text == "这个日落看得人不想说话"


def test_after_not_yet_nothing_is_sent_or_scheduled_until_the_user_speaks_again():
    from cyber_worker.automation.agent.tools.app import _do_app
    from cyber_worker.automation.agent.tools.control import _do_ask_user
    did = []
    rt = SimpleNamespace(_wait_answer=lambda *a, **k: "先不发", _unread=lambda run: False, put_off=lambda i: None,
                         _picked=lambda run, q, o, reply, about: reply,
                         _app_tool=lambda run, tool, a, said: did.append(a["action"]) or "改了：好")
    run = SimpleNamespace(text="明晚 8 点发到B站，先给我看", steps=[], offer=None)
    st = TaskState({}, threading.Event(), [])
    _do_ask_user(rt, Turn(run, Decision("", "ask_user", {"question": "发吗？", "options": post.options("B站", item_id=9)}),
                          st, ()))
    for a in ("schedule.add", "review.send"):
        _do_app(rt, Turn(run, Decision("", "app_do", {"action": a, "args": {}}), st, ()))
    assert not did and "不能替他发" in st.done[-1]
    st.steers.append("算了，发吧")
    _do_app(rt, Turn(run, Decision("", "app_do", {"action": "schedule.add", "args": {}}), st, ()))
    assert did == ["schedule.add"]


def test_sending_a_picture_to_a_person_or_group_is_handed_to_the_assistant(tmp_path):
    from cyber_worker.studio.commands import share
    (tmp_path / "captures/2026-12-27").mkdir(parents=True)
    (tmp_path / "captures/2026-12-27/a.png").write_bytes(b"x")
    said = []
    live = SimpleNamespace(say=lambda *a: said.append(a[0]), persona="p1")
    ctx = SimpleNamespace(st=SimpleNamespace(live=live, user_data=tmp_path), request=None)
    source = {"kind": "image", "id": "2026-12-27/a.png"}
    share.send(ctx, {"app": "微信", "to": "周末徒步群", "text": "周六走起", "source": source})
    assert said == ["把这张图发给微信上的「周末徒步群」，再跟一句「周六走起」（附图：截图编号 2026-12-27/a.png）"]
    with pytest.raises(ValueError, match="发给谁"):
        share.send(ctx, {"app": "微信", "to": " ", "source": source})


def test_choosing_a_file_takes_a_picture_number(tmp_path):
    from cyber_worker.automation.agent.tools.files import FileTools
    (tmp_path / "2026-12-27").mkdir()
    pic = tmp_path / "2026-12-27/a.png"
    pic.write_bytes(b"x")
    rt = SimpleNamespace(capture_dir=tmp_path)
    assert FileTools._file_named(rt, "2026-12-27/a.png") == str(pic.resolve())
    assert FileTools._file_named(rt, str(pic)) == str(pic) and FileTools._file_named(rt, "/no/such.png") == "/no/such.png"
