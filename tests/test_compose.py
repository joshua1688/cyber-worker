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


def test_rules_follow_what_is_posted():
    """同一个平台，发图、发视频、只发字各有各的规矩。"""
    pic, clip = Media("image", "/a.jpg"), Media("video", "/a.mp4")
    assert missing(brief(platform="抖音", media=(pic,))) == ""  # 抖音也能发图文
    assert "才能发" in missing(brief(platform="抖音")) and "只能发视频" in missing(brief(platform="B站", media=(pic,)))
    assert "又有图又有视频" in missing(brief(media=(pic, clip))) and missing(brief(platform="微博", media=(pic, clip))) == ""
    assert "最多 9 张" in missing(brief("moments", "朋友圈", media=(pic,) * 10))
    assert missing(brief(platform="某个新平台", media=(pic, clip))) == ""  # 不认识的平台不拦，看页面
    assert "标题" in problem({"text": "走完了"}, ME, brief(platform="抖音", media=(pic,)))
    assert "没有标题" in problem({"text": "走完了", "title": "海边"}, ME, brief(platform="抖音", media=(clip,)))


def test_instructions_pick_the_right_tab_and_let_the_page_win():
    r, _ = review()

    def told(platform, media, **meta):
        i = r.add(app=platform, to="我", draft="比想的好走", meta={
            "occasion": "post", "platform": platform, "media": [{"kind": k, "path": f"/p/{k}"} for k in media], **meta})
        return instruction(r.queue.get(i))
    assert "切到传图片" in told("小红书", ["image"], title="走完") and "切到传视频" in told("抖音", ["video"])
    assert "没给标题：有标题框也空着" in told("微博", []) and "只有文字" in told("微博", [])
    assert "没给标题" not in told("小红书", ["image"], title="走完") and "以页面上写的为准" in told("X", ["image"])


def test_compose_writes_with_the_platform_and_retries_once_on_a_bad_answer():
    llm = FakeLLM({"text": "走完了"},
                  {"text": "四个多小时，比想的好走", "title": "第一次走完这条海边线", "tags": ["#徒步", "海边"]}, {"made_up": []})
    got = compose(llm, ME, brief(), deai=False)
    assert (got.text, got.title, got.tags) == ("四个多小时，比想的好走", "第一次走完这条海边线", ("徒步", "海边"))
    asked = llm.asked[0][1].content
    assert "小红书" in asked and "想表达：第一次走完海边线" in asked
    assert "标题" in llm.asked[1][-1].content  # 第二次带着哪里不对


def test_a_post_with_only_words_is_checked_for_made_up_facts():
    facts = Brief("post", "转让儿童自行车，八成新，150 元", "小红书")
    llm = FakeLLM({"text": "娃长太快骑不了了，八成新，150 出", "title": "转让儿童自行车"}, {"made_up": ["娃长太快骑不了了"]},
                  {"text": "八成新，150 出，喜欢的来", "title": "转让儿童自行车"}, {"made_up": []})
    assert compose(llm, ME, facts, deai=False).text == "八成新，150 出，喜欢的来"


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
    assert got.startswith("打开 https://creator.xiaohongshu.com/publish/publish ")  # 直接去发内容的那一页
    assert ("发帖到小红书，标题：第一次走完，正文：比想的好走，话题：#徒步") in got
    assert "配图片和视频" in got and "/p/a.jpg、/p/b.mp4。" in got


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

    from cyber_worker.automation.agent.context import TaskState, Turn
    from cyber_worker.engine.planner.situation import Decision
    return Turn(run, Decision("", "to_review", args), TaskState({}, threading.Event(), []), ())


def test_a_written_post_goes_to_review_shows_a_preview_and_asks_whether_to_send(tmp_path):
    import cv2
    import numpy as np

    from cyber_worker.automation.agent.tools import post
    from cyber_worker.engine.voice.compose import Composed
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
    from cyber_worker.automation.agent.tools import post
    from cyber_worker.engine.voice.compose import Composed
    rt, run = _Rt(tmp_path, Composed("这是哪个海边")), _Run()
    args = {"occasion": "comment", "platform": "朋友圈", "gist": "问是哪", "post": {"read": 1}, "at": "20:00"}
    post.handle(rt, _turn(args, run))
    assert rt.briefs[0][0].post_who == "张三" and rt.added[0]["to"] == "张三"
    assert run.cards[0]["post"]["text"] == "周末徒步，终于看到海了"


def test_a_video_platform_without_a_video_is_sent_back_before_writing(tmp_path):
    from cyber_worker.automation.agent.tools import post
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
    said = instruction(r.queue.get(i))
    assert said.startswith("打开微信，发朋友圈，正文：写了一天代码，谁可以看：仅自己可见（发布页上照意思选")


def test_a_video_is_found_by_name_in_any_column_of_the_video_page(tmp_path):
    from types import SimpleNamespace

    from cyber_worker.automation.agent.tools.post import PostError, video_of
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
    assert os.path.join(os.getcwd(), "user_data/edits/海边/海边.mp4") + "。" in got  # 选文件框里从家目录算会找不到


def test_a_video_longer_than_the_platform_allows_is_asked_about_before_writing():
    from cyber_worker.engine.voice.compose import Media, missing

    short = brief(platform="朋友圈", occasion="moments", media=(Media("video", "/a.mp4", seconds=299.85),))
    assert missing(short, device="手机（练习机）") == ""
    assert "电脑版微信最长只能发 30 秒" in missing(short)  # 没接手机：电脑版发不了这么长
    long = brief(platform="朋友圈", occasion="moments", media=(Media("video", "/a.mp4", seconds=420),))
    assert "7 分钟" in missing(long) and "5 分钟" in missing(long) and "剪短" in missing(long)


def test_a_cut_videos_length_comes_from_its_edit_record(tmp_path):
    import json

    from cyber_worker.automation.agent.tools.post import seconds_of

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


def test_learned_tricks_reach_the_writer_but_other_memories_do_not():
    from cyber_worker.engine.memory import InMemoryStore, MemoryBook
    from cyber_worker.studio.wiring.compose import composer
    store = InMemoryStore()
    store.save([{"kind": "fact", "content": "住在三楼"}, {"kind": "writing", "content": "先顺着说，最后一句反转"}])
    llm = FakeLLM({"text": "腿没废，心先野了"})
    write = composer(lambda: llm, lambda: ME, tuple, lambda: MemoryBook(store).writing())
    assert write(brief("comment"), ()).text
    told = llm.asked[0][1].content
    assert "先顺着说，最后一句反转" in told and "三楼" not in told


def _video(tmp_path, summary=None):
    folder = tmp_path / "videos" / "海边一日"
    folder.mkdir(parents=True)
    (folder / "海边一日.mp4").write_bytes(b"x")
    (folder / "info.json").write_text(json.dumps({"seconds": 298}))
    if summary:
        (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return folder / "海边一日.mp4"


def _poster(tmp_path, got):
    rt = _Rt(tmp_path, got)
    rt.video_dir, rt.summarize, ids = str(tmp_path / "videos"), lambda *a: None, iter(range(7, 99))
    rt._review = lambda **kw: (rt.added.append(kw), next(ids))[1]
    run = _Run()
    run.id, run.watch_told, run.unattended, run.said = "r1", set(), False, []
    return rt, run


def test_several_platforms_are_written_together_and_asked_about_once(tmp_path):
    from cyber_worker.automation.agent.tools import post
    from cyber_worker.engine.voice.compose import Composed
    path = _video(tmp_path, {"overall": "在海边走了一圈", "parts": [{"text": "先看日出"}]})
    rt, run = _poster(tmp_path, Composed("海风很大"))
    c = _turn({"occasion": "post", "platforms": ["抖音", "小红书", "B站"], "gist": "海边一天",
               "media": [{"file": str(path)}]}, run)
    post.handle(rt, c)
    assert [b.platform for b, _ in rt.briefs] == ["抖音", "小红书", "B站"] and len(run.cards) == 3
    assert "先看日出" in rt.briefs[0][0].media[0].note and rt.briefs[0][0].media[0].seen
    assert len({a["meta"]["batch"] for a in rt.added}) == 1
    options = c.redo.args["options"]
    assert [o["title"] for o in options] == ["全部发", "先都不发"]
    assert post.declined(options, 1, "先都不发") == [7, 8, 9] and post.declined(options, 0, "全部发") == []
    assert post.declined(options, None, "只发抖音和哔哩哔哩") == [8]  # 没点名的留着
    assert post.declined(options, None, "除了抖音都发") == []         # 说法绕的不猜


def test_a_video_nobody_has_looked_at_is_analysed_before_writing_about_it(tmp_path):
    from cyber_worker.automation.agent.tools import post
    from cyber_worker.engine.voice.compose import Composed
    path = _video(tmp_path)
    rt, run = _poster(tmp_path, Composed("海风很大"))
    args = {"occasion": "post", "platforms": ["抖音", "B站"], "gist": "海边一天", "media": [{"file": str(path)}]}
    c = _turn(args, run)
    post.handle(rt, c)
    assert not rt.briefs and "video_brief" in c.task.done[-1] and c.redo is None
    post.handle(rt, _turn(args, run))  # 分析不成：第二次照样写，不来回拦
    assert len(rt.briefs) == 2 and not rt.briefs[0][0].media[0].seen


def test_what_a_video_does_not_say_counts_as_invented():
    seen = brief(platform="抖音", media=(Media("video", "/a.mp4", "从第 1 关打到第 23 关，失败 3 次", 298, "过关", True),))
    assert "编的" in problem({"text": "第15关那个机制绝了"}, ME, seen)
    assert "编的" in problem({"text": "中间卡了五次"}, ME, seen)
    assert problem({"text": "五分钟看完23关，中间失败三次"}, ME, seen) == ""


def test_claims_without_numbers_are_checked_against_what_is_known_about_the_video():
    b = brief(platform="抖音", media=(Media("video", "/a.mp4", "从第 1 关打到第 23 关，是剪过的", 298, "过关", True),))
    llm = FakeLLM({"text": "一口气打完，中间没剪"}, {"made_up": ["中间没剪", "成稿里没有的话"]},
                  {"text": "从第1关打到第23关"}, {"made_up": []})
    got = compose(llm, ME, b, deai=False)
    assert got.text == "从第1关打到第23关" and "「中间没剪」资料里没有" in llm.asked[2][-1].content
    assert "成稿里没有的话" not in llm.asked[2][-1].content


def test_the_note_about_a_cut_video_says_so_and_drops_shot_numbers(tmp_path):
    from cyber_worker.automation.agent.tools.post import video_note
    path = _video(tmp_path, {"overall": "过关，最后回到镜头23"})
    (path.parent / "edit.json").write_text(json.dumps({"duration": 1557.5, "kept": 298.5}))
    assert video_note(path) == "4 分 58 秒，是剪过的：原片 25 分 57 秒，过关，最后回到前面的画面"


def test_the_writer_sees_the_frames_of_an_analysed_video(tmp_path):
    import cv2
    import numpy as np

    from cyber_worker.automation.agent.tools.post import looks, video_media
    path = _video(tmp_path, {"overall": "没人说话"})
    grid = path.parent / "grid.jpg"
    cv2.imwrite(str(grid), np.full((40, 60, 3), 90, np.uint8))
    (path.parent / "brief.json").write_text(json.dumps({"video": str(path), "grids": [str(grid)]}))
    media = video_media(path, tmp_path / "videos")
    assert media.frames == (str(grid),) and len(looks([media])) == 1


def test_a_claim_that_stays_after_every_retry_is_cut_out_of_the_text():
    b = brief(platform="抖音", media=(Media("video", "/a.mp4", "从第 1 关打到第 23 关", 298, "过关", True),))
    again = [{"text": "从第1关打到第23关，手都点麻了，看完挺解压"}, {"made_up": ["手都点麻了"]}]
    got = compose(FakeLLM(*again, *again, *again), ME, b, deai=False)
    assert got.text == "从第1关打到第23关，看完挺解压"


def test_a_platform_whose_text_could_not_be_written_is_not_called_written(tmp_path):
    from cyber_worker.automation.agent.tools import post
    path = _video(tmp_path, {"overall": "海边"})
    rt, run = _poster(tmp_path, None)
    c = _turn({"occasion": "post", "platforms": ["微博", "快手"], "gist": "海边一天", "media": [{"file": str(path)}]}, run)
    post.handle(rt, c)
    assert not rt.added and c.redo is None and "微博：to_review 没成" in c.task.done[0]


def test_a_made_up_name_is_dropped_from_the_tags_too():
    b = brief(platform="抖音", media=(Media("video", "/a.mp4", "从第 1 关打到第 23 关", 298, "过关", True),))
    again = [{"text": "从第1关打到第23关，看完挺解压", "tags": ["某某工坊", "解压"]}, {"made_up": ["#某某工坊"]}]
    llm = FakeLLM(*again, *again, *again)
    got = compose(llm, ME, b, deai=False)
    assert got.tags == ("解压",) and "水印" in llm.asked[0][1].content


def test_an_analysed_video_shows_its_shots_instead_of_the_cover(tmp_path, monkeypatch):
    from cyber_worker.automation.agent.tools import post
    monkeypatch.setattr(post, "_look", lambda p: p.name.encode())
    for name in ("cover.jpg", "grid.jpg"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(post.library, "cover_of", lambda p: tmp_path / "cover.jpg")
    video = str(tmp_path / "a.mp4")
    assert post.looks([Media("video", video, frames=(str(tmp_path / "grid.jpg"),))]) == (b"grid.jpg",)
    assert post.looks([Media("video", video)]) == (b"cover.jpg",)


SHOT = (Media("image", "/a.png"),)


def test_a_chat_picture_is_written_from_its_words_not_from_an_unreadable_image():
    b = brief(media=SHOT, about_ai=True, transcript="我：排 7 天增肌餐\n助手：每天 40 元")
    llm = FakeLLM({"text": "聊到凌晨 3 点", "title": "增肌餐"}, {"text": "让它排了 7 天增肌餐，熬了一夜", "title": "增肌餐"},
                  {"made_up": ["熬了一夜"]}, {"text": "让它排了 7 天增肌餐", "title": "增肌餐"}, {"made_up": []})
    got = compose(llm, ME, b, (b"tiny",), deai=False)
    assert got.text == "让它排了 7 天增肌餐" and not any(m.images for ask in llm.asked for m in ask)
    assert "每天 40 元" in llm.asked[0][1].content and "编的" in llm.asked[1][-1].content


def test_a_sentence_carried_over_from_an_earlier_version_is_noticed():
    from cyber_worker.engine.voice.compose import reused
    past = ("问啥都答。感觉我现在的智商，全靠它在线撑着，离谱",)
    assert reused("排完了增肌餐。感觉我现在的智商全靠它在线撑着哈哈", past) == "感觉我现在的智商全靠它在线撑着"
    assert not reused("让它排了增肌餐，又算了养老金", past) and not reused("随便写", ())


def test_another_version_knows_every_earlier_one_and_is_rewritten_when_it_is_nearly_the_same():
    old = "救命，这个聊天框密密麻麻全是字，本来想问个技术问题，绕得我头都晕了"
    b = brief(media=SHOT, past=("第一版说的是别的事情", old))
    llm = FakeLLM({"text": "这个聊天框密密麻麻全是字。本来想问个技术问题，绕得我头晕", "title": "a"},
                  {"text": "海风一吹什么都忘了", "title": "b"})
    assert compose(llm, ME, b, deai=False).text == "海风一吹什么都忘了"
    assert old[:14] in llm.asked[0][1].content and old not in llm.asked[0][1].content  # 只说开头：给全文会照着抄
    assert "以前写过了" in llm.asked[1][-1].content and not any(m.role == "assistant" for m in llm.asked[1])
    same = {"text": old, "title": "a"}
    assert compose(FakeLLM(same, same, same), ME, b, deai=False).text == old  # 怎么改都像：给出来，不说写不出


def test_a_made_up_title_is_replaced_by_the_first_words_of_the_text():
    b = brief(media=SHOT, transcript="我：排增肌餐\n助手：好")
    text = "让它排了增肌餐，写得挺细的，一天三顿都有"
    llm = FakeLLM({"text": text + "\n\n#AI #健身", "title": "比我前任靠谱", "tags": ["AI"]}, {"made_up": ["比我前任靠谱"]})
    got = compose(llm, ME, b, deai=False)
    assert (got.title, got.text) == ("让它排了增肌餐", text)  # 编的只占一小块：直接删，不重写
