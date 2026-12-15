"""评论、发帖、朋友圈：平台规格、写作模块的硬规矩、送审后交给助手的话、定时发、卡片上改。"""
import datetime
import json

import pytest

from cyber_worker.engine.ports.llm import Message
from cyber_worker.engine.review import Review, instruction, when_of
from cyber_worker.engine.tone.generator import Persona
from cyber_worker.engine.voice import platforms
from cyber_worker.engine.voice.compose import Brief, Media, Refused, compose, missing, problem
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue

ME = Persona(name="小周", style="短句", never_people=("老王",))


class FakeLLM:
    model = "m"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages: list[Message], **kw) -> str:
        self.asked.append(messages)
        return json.dumps(self.answers.pop(0), ensure_ascii=False)


def brief(occasion="post", platform="小红书", **kw):
    return Brief(occasion, "第一次走完海边线，比想的好走", platform, **kw)


def test_platforms_are_found_by_name_or_alias_and_unknown_ones_are_generic_posts():
    assert platforms.find("B站").name == "哔哩哔哩"
    assert platforms.find("推特").name == "X"
    assert platforms.find("小红书 App").name == "小红书"
    assert platforms.occasion_of("朋友圈", "post") == "moments"
    assert platforms.find("某个新平台").name == "某个新平台" and platforms.occasion_of("某个新平台") == "post"
    assert platforms.tag_text(platforms.find("微博"), ["徒步"]) == "#徒步#"


def test_each_platform_has_its_own_rules():
    xhs = brief()
    assert "标题" in problem({"text": "走完了"}, ME, xhs)
    assert problem({"text": "走完了", "title": "第一次走完这条海边线"}, ME, xhs) == ""
    moments = brief("moments", "朋友圈")
    assert "话题" in problem({"text": "海风吹了一下午 #徒步"}, ME, moments)
    assert "不能超过 140" in problem({"text": "好" * 141}, ME, moments)
    assert "不能超过 280" in problem({"text": "a" * 281}, ME, brief(platform="X"))
    assert "正文不能空" in problem({"text": ""}, ME, moments)
    with_pic = brief("moments", "朋友圈", media=(Media("image", "/a.jpg"),))
    assert problem({"text": ""}, ME, with_pic) == ""  # 只发图不配字
    assert "AI" in problem({"text": "作为AI我也想去"}, ME, moments)


def test_video_platforms_need_a_video_before_anything_is_written():
    assert "视频" in missing(brief(platform="抖音"))
    assert missing(brief(platform="抖音", media=(Media("video", "/a.mp4"),))) == ""
    assert missing(brief(platform="小红书")) == ""


def test_compose_writes_with_the_platform_and_retries_once_on_a_bad_answer():
    llm = FakeLLM({"text": "走完了"},
                  {"text": "四个多小时，比想的好走", "title": "第一次走完这条海边线", "tags": ["#徒步", "海边"]})
    got = compose(llm, ME, brief(), deai=False)
    assert (got.text, got.title, got.tags) == ("四个多小时，比想的好走", "第一次走完这条海边线", ("徒步", "海边"))
    asked = llm.asked[0][1].content
    assert "小红书" in asked and "想表达：第一次走完海边线" in asked
    assert "标题" in llm.asked[1][-1].content  # 第二次带着哪里不对


def test_compose_never_writes_to_people_on_the_never_list():
    with pytest.raises(Refused):
        compose(FakeLLM(), ME, Brief("comment", "夸一句", "朋友圈", post_who="老王", post_text="新车"))


def review():
    started = []
    return Review(SqliteReviewQueue(connect(":memory:")), lambda t, **kw: started.append(t) or "r1", lambda: None), started


def test_instructions_say_where_what_and_which_files():
    r, _ = review()
    c = r.add(app="微信", to="张三", draft="这是哪个海边", said="周末徒步，终于看到海了", meta={"occasion": "comment"})
    assert instruction(r.queue.get(c)) == "打开微信，在「张三」发的那条（「周末徒步，终于看到海了」）下面评论：这是哪个海边"
    m = r.add(app="小红书", to="我", draft="比想的好走", meta={
        "occasion": "post", "platform": "小红书", "title": "第一次走完", "tags": ["徒步"],
        "media": [{"kind": "image", "path": "/p/a.jpg"}, {"kind": "video", "path": "/p/b.mp4"}]})
    got = instruction(r.queue.get(m))
    assert got.startswith("打开小红书，发帖到小红书，标题：第一次走完，正文：比想的好走，话题：#徒步")
    assert "配图片和视频" in got and got.endswith("/p/a.jpg、/p/b.mp4")


def test_a_post_with_only_pictures_can_be_sent_and_edits_are_kept_apart_from_the_draft():
    r, _ = review()
    i = r.add(app="微信", to="我", draft="海风吹了一下午", meta={"occasion": "moments",
                                                           "media": [{"kind": "image", "path": "/p/a.jpg"}]})
    r.edit(i, text="")
    got = r.approve(i)
    assert got.status == "approved" and got.edited
    assert "不配字" in instruction(got)


def test_a_text_post_without_text_is_refused():
    r, _ = review()
    i = r.add(app="微信", to="我", draft="", meta={"occasion": "moments"})
    with pytest.raises(ValueError):
        r.approve(i)


def test_scheduled_send_waits_until_the_time():
    now = datetime.datetime(2026, 12, 10, 18, 0)
    assert when_of("20:00", now) == "2026-12-10T20:00:00"
    assert when_of("08:30", now) == "2026-12-11T08:30:00"  # 过了就是明天
    with pytest.raises(ValueError):
        when_of("明天", now)
    r, started = review()
    i = r.add(app="微信", to="我", draft="周末快乐", meta={"occasion": "moments"})
    got = r.approve(i, at="23:59")
    assert got.send_after.endswith("23:59:00")
    r.tick()
    assert not started  # 没到点不发


class _Run:
    def __init__(self):
        self.text, self.cards, self.feed = "帮我把今天拍的海发个朋友圈", [], [
            {"who": "张三", "text": "周末徒步，终于看到海了", "time": "2小时前", "pics": []}]


class _Rt:
    def __init__(self, tmp_path, got):
        import threading
        self.capture_dir, self.video_dir, self._lock = tmp_path, None, threading.Lock()
        self.added, self.briefs, self._got = [], [], got
        self.compose = self._compose

    def _compose(self, brief, images):
        self.briefs.append((brief, images))
        return self._got

    def _review(self, **kw):
        self.added.append(kw)
        return 7


def _turn(args, run):
    import threading

    from cyber_worker.engine.planner.situation import Decision
    from cyber_worker.flow.agent.context import TaskState, Turn
    return Turn(run, Decision("", "to_review", args), TaskState({}, threading.Event(), []), ())


def test_a_written_post_goes_to_review_shows_a_preview_and_asks_whether_to_send(tmp_path):
    import cv2
    import numpy as np

    from cyber_worker.engine.voice.compose import Composed
    from cyber_worker.flow.agent.tools import post
    pic = tmp_path / "sea.jpg"
    cv2.imwrite(str(pic), np.full((40, 60, 3), 200, np.uint8))
    rt, run = _Rt(tmp_path, Composed("海风吹了一下午")), _Run()
    c = _turn({"occasion": "moments", "platform": "朋友圈", "gist": "今天在海边很放松", "media": [{"file": str(pic)}]}, run)
    post.handle(rt, c)
    brief, images = rt.briefs[0]
    assert brief.occasion == "moments" and len(images) == 1  # 模型看得到配的图
    added = rt.added[0]
    assert added["draft"] == "海风吹了一下午" and added["meta"]["media"] == [{"kind": "image", "path": str(pic)}]
    assert run.cards[0]["kind"] == "post" and run.cards[0]["id"] == 7
    assert c.redo.tool == "ask_user" and [o["title"] for o in c.redo.args["options"]] == ["现在发", "先不发"]


def test_a_comment_takes_the_post_it_answers_from_what_was_just_read(tmp_path):
    from cyber_worker.engine.voice.compose import Composed
    from cyber_worker.flow.agent.tools import post
    rt, run = _Rt(tmp_path, Composed("这是哪个海边")), _Run()
    args = {"occasion": "comment", "platform": "朋友圈", "gist": "问是哪", "post": {"read": 1}, "at": "20:00"}
    post.handle(rt, _turn(args, run))
    assert rt.briefs[0][0].post_who == "张三" and rt.added[0]["to"] == "张三"
    assert run.cards[0]["post"]["text"] == "周末徒步，终于看到海了"


def test_a_video_platform_without_a_video_is_sent_back_before_writing(tmp_path):
    from cyber_worker.flow.agent.tools import post
    rt, run = _Rt(tmp_path, None), _Run()
    c = _turn({"occasion": "post", "platform": "抖音", "gist": "周末去海边"}, run)
    post.handle(rt, c)
    assert not rt.briefs and "视频" in c.task.done[-1] and c.redo is None


def test_numbers_and_titles_nobody_gave_are_invented_unless_there_are_pictures():
    b = Brief("post", "安利一部最近看完的国产剧", "微博")
    assert "编的" in problem({"text": "《漫长的季节》看完了，停车费20"}, ME, b)
    assert problem({"text": "看完一部剧，挺好"}, ME, b) == ""
    seen = Brief("post", "安利一部剧", "微博", media=(Media("image", "/a.jpg"),))
    assert problem({"text": "《漫长的季节》看完了"}, ME, seen) == ""


def test_numbers_written_in_chinese_count_too():
    b = Brief("post", "吐槽一下今天地铁又故障晚到了", "微博")
    assert "编的" in problem({"text": "晚点了整整二十分钟"}, ME, b)
    assert "编的" in problem({"text": "凌晨两点还在公司"}, ME, brief("moments", "朋友圈"))
    assert problem({"text": "又晚了，差一点迟到"}, ME, b) == ""
    assert problem({"text": "转行一年了，累"}, ME, Brief("post", "转行做设计一年的感受", "微博")) == ""


def test_who_can_see_it_goes_into_the_instruction():
    r, _ = review()
    i = r.add(app="微信", to="我", draft="写了一天代码", meta={"occasion": "moments", "audience": "仅自己可见"})
    assert instruction(r.queue.get(i)).endswith("正文：写了一天代码，谁可以看：仅自己可见")


def test_a_video_is_found_by_name_in_any_column_of_the_video_page(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.flow.agent.tools.post import PostError, video_of
    videos = tmp_path / "videos"
    for root in (videos, tmp_path / "edits"):
        d = root / "企业为什么需要FDE"
        d.mkdir(parents=True)
        (d / "企业为什么需要FDE.mp4").write_bytes(b"x")
        (d / "info.json").write_text("{}")
    (tmp_path / "edits" / "海边").mkdir()
    (tmp_path / "edits" / "海边" / "海边一日.mp4").write_bytes(b"x")
    (tmp_path / "edits" / "海边" / "info.json").write_text("{}")
    rt = SimpleNamespace(video_dir=str(videos))
    assert video_of(rt, "海边").parent.parent.name == "edits"
    assert video_of(rt, "为什么需要FDE", "剪好的").parent.parent.name == "edits"
    with pytest.raises(PostError, match="from"):
        video_of(rt, "为什么需要FDE")


def test_relative_media_paths_are_handed_over_in_full():
    import os

    r, _ = review()
    c = r.add(app="微信", to="朋友圈", draft="海边", meta={
        "occasion": "moments", "media": [{"kind": "video", "path": "user_data/edits/海边/海边.mp4"}]})
    got = instruction(r.queue.get(c))
    assert got.endswith(os.path.join(os.getcwd(), "user_data/edits/海边/海边.mp4"))  # 选文件框里从家目录算会找不到


def test_a_video_longer_than_the_platform_allows_is_asked_about_before_writing():
    from cyber_worker.engine.voice.compose import Media, missing

    short = brief(platform="朋友圈", occasion="moments", media=(Media("video", "/a.mp4", seconds=299.85),))
    assert missing(short) == ""
    long = brief(platform="朋友圈", occasion="moments", media=(Media("video", "/a.mp4", seconds=420),))
    assert "7 分钟" in missing(long) and "5 分钟" in missing(long) and "剪短" in missing(long)


def test_a_cut_videos_length_comes_from_its_edit_record(tmp_path):
    import json

    from cyber_worker.flow.agent.tools.post import seconds_of

    (tmp_path / "海边.mp4").write_bytes(b"x")
    assert seconds_of(tmp_path / "海边.mp4") == 0  # 不知道
    (tmp_path / "edit.json").write_text(json.dumps({"duration": 759, "kept": 299.85}), encoding="utf-8")
    assert seconds_of(tmp_path / "海边.mp4") == 299.85


def test_a_post_with_its_video_attached_does_not_call_it_that_video():
    from cyber_worker.engine.voice.compose import Media, problem

    with_video = brief(platform="朋友圈", occasion="moments", media=(Media("video", "/a.mp4"),))
    assert "这个" in problem({"text": "看完那个FDE视频悟了"}, ME, with_video)
    assert problem({"text": "看完这个视频悟了"}, ME, with_video) == ""
    bare = brief(platform="朋友圈", occasion="moments")
    assert problem({"text": "昨天刷到的那个视频挺好"}, ME, bare) == ""  # 没配：说的就是别处的
