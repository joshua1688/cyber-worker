"""用户说的是哪个视频：名字不全、打错字、只说内容都认；对上好几个就列出来问，不替他挑。"""
import json
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.state import Run
from cyber_worker.automation.live import LiveRunner
from cyber_worker.automation.media import library, which_video


def record(root, title, at, analysed=""):
    day = root / "recordings" / at[:10]
    day.mkdir(parents=True, exist_ok=True)
    stem = f"{title}-{at[11:].replace(':', '')}"
    (day / f"{stem}.mp4").write_bytes(b"x")
    (day / f"{stem}.json").write_text(json.dumps({"title": title, "started": at, "seconds": 319}))
    if analysed:
        folder = root / "videos" / stem
        folder.mkdir(parents=True)
        library.save_json(folder, library.BRIEF, {"video": str(day / f"{stem}.mp4"), "shots": []})
        library.save_json(folder, library.SUMMARY, {"overall": analysed, "parts": []})
    return day / f"{stem}.mp4"


@pytest.fixture
def root(tmp_path):
    (tmp_path / "videos").mkdir()
    record(tmp_path, "借手机刷抖音12个视频，看2个评论区", "2026-12-15T21:11:10")
    record(tmp_path, "借手机刷抖音看评论区", "2026-12-14T09:00:00")
    record(tmp_path, "借手机刷抖音看评论区", "2026-12-16T09:00:00")
    record(tmp_path, "做IQ测试并报告分数", "2026-12-01T10:00:00", analysed="答题，最后讲到养老院的一道题")
    return tmp_path


def who(root, words):
    return which_video.match(words, which_video.known(root / "videos"))


@pytest.mark.parametrize("words,name,why", [
    ("借手机刷抖音12个视频，看2个评论区", "借手机刷抖音12个视频，看2个评论区", "一样"),
    ("刷抖音12个视频", "借手机刷抖音12个视频，看2个评论区", "包含"),
    ("刷斗音12个视频的那个录像", "借手机刷抖音12个视频，看2个评论区", "读音一样"),
    ("讲养老院的那个", "做IQ测试并报告分数", "内容"),
])
def test_one_video_is_recognised(root, words, name, why):
    got = who(root, words)
    assert got.one is not None and (got.one.name, got.why) == (name, why)


def test_several_videos_are_listed_newest_first(root):
    assert [k.at[:10] for k in who(root, "那个刷抖音的视频").several] == ["2026-12-16", "2026-12-15", "2026-12-14"]
    assert len(who(root, "借手机刷抖音看评论区").several) == 2  # 同名的两个也分不出来
    assert who(root, "周末徒步").one is None and not who(root, "周末徒步").several


def edit(r, run, path):
    return r._start_edit(run, SimpleNamespace(think="", args={"path": path, "what": "小女孩跳舞"}))


def test_editing_asks_instead_of_taking_the_newest(root):
    r, run = LiveRunner(None), Run("r1", "把刷抖音那个视频里小女孩跳舞那段剪下来")
    r.video_dir = root / "videos"
    got = edit(r, run, "刷抖音")
    assert "对得上 3 个" in got and "ask_user" in got and "12-15 21:11 · 5:19" in got
    path = next(p for p, n in run.which.items() if "12个" in n)
    assert "ask_user 问是哪一个" in edit(r, run, path)                          # 没问就挑了一个：退回去
    run.choices.append({"question": "是哪个", "options": [], "picked": 0})
    assert r._which_video(run, "video_edit", path)[0].path.name.startswith("借手机刷抖音12个")  # 问过了：接着往下做
    assert "最近的有" in edit(r, Run("r2", "剪徒步"), "周末徒步")            # 一个都不像：列最近的


def test_finding_in_a_video_not_analysed_says_so_and_names_it(root):
    r, run = LiveRunner(None), Run("r1", "刷抖音12个视频里小女孩跳舞在哪")
    r.video_dir, r.find_moment = root / "videos", lambda *a, **k: None
    got = r._start_find(run, SimpleNamespace(think="", args={"video": "刷抖音12个视频", "what": "小女孩跳舞"}))
    assert "还没做过视频分析" in got and "借手机刷抖音12个视频" in got


def test_a_full_name_filled_in_by_the_model_is_checked_against_the_users_words(root):
    """用户只说了「刷抖音那个」，模型自己填了全名：原话对得上好几个，照样先问。"""
    r = LiveRunner(None)
    r.video_dir = root / "videos"
    full = "借手机刷抖音12个视频，看2个评论区"
    vague = r._which_video(Run("r1", "把刷抖音那个录像里小女孩跳舞那段剪下来"), "video_edit", full)
    assert vague[0] is None and "ask_user" in vague[1]
    clear = r._which_video(Run("r2", "把刷斗音12个视频那个录像里跳舞那段剪下来"), "video_edit", full)
    assert clear[0].name == full
    asked = Run("r4", "把刷抖音那个录像里跳舞那段剪下来")
    r._which_video(asked, "video_edit", full)
    asked.choices.append({"question": "是哪个", "options": [], "picked": 0})
    assert r._which_video(asked, "video_edit", full)[0].name == full
    assert r._which_video(Run("r5", "刷抖音那个再剪一段猫的"), "video_edit", full)[0].name == full  # 挑过了：接着聊不再问
    later = r._which_video(Run("r3", "前面再多留 5 秒"), "video_edit", full)  # 接着上一句说的，没提名字
    assert later[0].name == full
    every = Run("r6", "把刷抖音的录像都剪一下")
    r._chosen_video = None
    assert r._which_video(every, "video_edit", full)[0].name == full  # 说的是全部：一个一个来


def test_a_video_named_in_the_users_words_is_used_when_the_model_leaves_it_out(root):
    r = LiveRunner(None)
    r.video_dir = root / "videos"
    said = lambda text: r._named_video(SimpleNamespace(text=text, said=[]))  # noqa: E731
    assert said("本地的「做IQ测试并报告分数」，要答题的几段") == "做IQ测试并报告分数"
    assert said("本地的「借手机刷抖音看评论区」") == ""  # 对上两个：照旧问
    assert said("找出「答题」的几段") == "" and said("再找一遍") == ""
