"""Tool-specific checks: show, web, zoom, scroll, wait, app changes, skills, games, links."""

from __future__ import annotations

from dataclasses import replace

import pytest
from planner_fakes import (
    ACTIONS,
    LINK,
    SEARCH,
    SEND,
)

from cyber_worker.engine import planner
from cyber_worker.engine.planner import (
    Rejected,
    Situation,
    check,
    describe,
    plan,
    system_prompt,
    tool_specs,
)


def test_history_is_shown_and_counts_as_what_the_user_said():
    s = Situation(task="再发一遍", operations=(SEND,), history=(("给家庭群发一句好", "发好了"),))
    assert "用户：给家庭群发一句好" in describe(s)
    args = {"tool": "reuse_workflow", "args": {"workflow": "群里发消息", "inputs": {"群名": "家庭群", "消息内容": "好"}}}
    assert check(args, s).tool == "reuse_workflow"


def test_reading_everything_needs_the_end_and_nothing_folded():
    fin = {"tool": "finish", "args": {"result": "有 3 条"}}
    s = Situation(task="把评论全部看完，告诉我几条说退款", building="看评论", screen=(("e1", "大胡：退款"),),
                  done=("滚动 down",))
    with pytest.raises(Rejected, match="到头"):
        check(fin, s)
    ended = replace(s, done=("滚动 down", "滚动 down（到头了：再往这边滚也不会有新内容）"))
    assert check(fin, ended).tool == "finish"
    folded = replace(ended, screen=(("e1", "大胡：退款"), ("e2", "共 5 条回复，点击查看")))
    with pytest.raises(Rejected, match="没点开"):
        check(fin, folded)
    endless = replace(s, task="把信息流全部看完")
    assert check({"tool": "finish", "args": {"result": "一直有新内容，看不完，看了 60 条"}}, endless).tool == "finish"
    assert check(fin, replace(s, task="帮我看看第一条评论")).tool == "finish"
    game = replace(s, task="用方向键吃掉所有果子过关")  # 不是读东西：吃完了就能说做完了
    assert check(fin, game).tool == "finish"
    whole = replace(s, done=("截长图按范围读（「昨天」）：读了 12 条。两头的边界都看到了，读全了：条数和头尾就是这些",))
    assert check(fin, whole).tool == "finish"  # 截长图把要的那一段读全了：不用再一屏屏滚到头
    recent = replace(s, task="看最近三天的朋友圈", done=())  # 一段时间里的：只看了露出来的那屏不算，要按时间读
    with pytest.raises(Rejected, match="since"):
        check(fin, recent)
    assert check(fin, replace(recent, done=("截长图按范围读（「比「3天」早的」）：读了 9 条，读全了",))).tool == "finish"


def test_the_screen_is_shown_one_entry_per_line_with_new_items_marked():
    s = Situation(task="x", screen=(("e1", "李四"), ("e2", "新开的面馆"), ("e3", "评论"), ("e4", "王五"), ("e5", "评论")),
                  groups={"e1": 1, "e2": 1, "e3": 1, "e4": 2, "e5": 2}, fresh=frozenset({"e5"}))
    text = describe(s)
    assert "[e1] 李四 [e2] 新开的面馆 [e3] 评论\n[e4] 王五 ＋[e5] 评论" in text


def test_describe_shows_what_the_model_needs():
    text = describe(Situation(task="搜键盘", operations=(SEARCH, SEND), done=("点了搜索框",), screen=(("e1", "登录"),)))
    assert "京东搜索商品" in text and "会发送" in text and "点了搜索框" in text and "[e1] 登录" in text


def test_find_only_when_the_screen_was_not_listed_in_full():
    full = Situation(task="x", building="试试", screen=(("e1", "保存"),))
    with pytest.raises(Rejected):
        check({"tool": "find", "args": {"text": "保存"}}, full)
    cut = Situation(task="x", building="试试", screen=(("e1", "保存"),), screen_note="还有约 3 项没列出")
    assert check({"tool": "find", "args": {"text": "购物车"}}, cut).tool == "find"


def test_a_game_guesses_instead_of_asking_which_cell():
    s = Situation(task="点开所有没有雷的格子", building="扫雷", tolerant=True, screen=(("e1", "1行4列未开"),))
    with pytest.raises(Rejected, match="能重来"):
        check({"tool": "ask_user", "args": {"question": "无法确定哪个格子有雷，您想让我点哪个？"}}, s)


def test_a_game_that_thought_too_long_decides_without_thinking_next_time():
    seen = []

    class L:
        model = "m"

        def chat(self, messages, **kw):
            seen.append(kw.get("think"))
            return '{"think": "直接走", "tool": "finish", "args": {"result": "好"}}'

    game = Situation(task="玩华容道", tolerant=True, turn_based=True)
    plan(L(), game)
    plan(L(), game, hurry=True)
    plan(L(), Situation(task="发消息"), hurry=True)  # 错不起的：催过也照样想
    assert seen == [True, False, True]


def test_after_two_timeouts_a_game_stops_waiting_for_thinking():
    from cyber_worker.engine.planner import SLOW_TIMES, hurried

    game = Situation(task="玩华容道", tolerant=True, turn_based=True)
    assert not hurried(game, SLOW_TIMES - 1) and hurried(game, SLOW_TIMES)
    assert not hurried(Situation(task="发消息"), 9)  # 错不起的：超时多少次都照样想


def test_looking_something_up_on_the_web_needs_no_workflow_first():
    from cyber_worker.engine.planner import check

    s = Situation(task="上网查一下长江多长")
    url = "https://example.com/s?wd=长江 全长"
    assert check({"think": "直接搜", "tool": "open", "args": {"target": url}}, s).tool == "open"
    after = Situation(task="上网查一下长江多长", done=(f"打开 {url}",), screen=(("e1", "长江_百科"),))
    assert check({"think": "点开百科", "tool": "click", "args": {"target": "e1"}}, after).tool == "click"


def test_open_takes_a_program_name_not_the_whole_task():
    s = Situation(task="打开计算器算一下2+2等于多少？", building="计算器算术")
    with pytest.raises(Rejected, match="只写程序名"):
        check({"think": "打开", "tool": "open", "args": {"target": "计算器算一下2+2等于多少"}}, s)
    assert check({"think": "打开", "tool": "open", "args": {"target": "计算器"}}, s).tool == "open"
    assert check({"think": "打开", "tool": "open", "args": {"target": "3D Maze"}}, s).tool == "open"
    named = Situation(task="在直播窗里打开「TextEdit」")  # 程序名正好 8 个字母、又在原话里：是名字，不是要做的事
    assert check({"think": "打开", "tool": "open", "args": {"target": "TextEdit"}}, named).tool == "open"
    assert check({"think": "打开", "tool": "open", "args": {"target": "https://example.com/s?wd=2+2"}}, s).tool == "open"


def test_while_a_background_job_runs_the_model_only_waits_answers_or_stops_it():
    from cyber_worker.engine.planner import tool_specs
    busy = Situation(task="贪吃蛇连续玩3局", jobs=("game1：玩「贪吃蛇」3 局，已打完 1 局（每局 182 分）",),
                     new_words=("现在几分？",))
    waited = check({"tool": "wait_agent", "args": {}, "think": "等它", "reply": "第 1 局 182 分，第 2 局打着呢"}, busy)
    assert waited.tool == "wait_agent" and waited.reply == "第 1 局 182 分，第 2 局打着呢"   # 插话照进度回一句
    assert check({"tool": "job_kill", "args": {"job": "game1"}, "think": "停"}, busy).tool == "job_kill"
    for tool, args in (("finish", {"result": "玩完了"}), ("open", {"target": "计算器"})):
        with pytest.raises(Rejected, match="后台任务还在跑"):
            check({"tool": tool, "args": args, "think": "x"}, busy)
    quiet = Situation(task="分析这个视频", jobs=("video1：视频分析，已完成 40%",))
    with pytest.raises(Rejected, match="用户没叫停"):   # 用户没说话：模型自己不能停掉再重来
        check({"tool": "job_kill", "args": {"job": "video1"}, "think": "上一个还在分析，先停掉它"}, quiet)
    told = Situation(task="分析这个视频", jobs=quiet.jobs, steers=("别分析了",))
    assert check({"tool": "job_kill", "args": {"job": "video1"}, "think": "停"}, told).tool == "job_kill"
    idle = Situation(task="贪吃蛇连续玩3局")
    with pytest.raises(Rejected, match="没有在跑的后台任务"):
        check({"tool": "wait_agent", "args": {}, "think": "等"}, idle)
    assert tool_specs(busy) == tool_specs(idle)   # 工具列表不变，跑着时只能用哪几个由 check 拦
    assert "后台任务" in describe(busy) and "game1" in describe(busy)


def test_play_game_rounds_follow_what_the_user_said():
    """说了几局就玩几局：模型把「回放工作流打开游戏」算成一局、只安排 2 局，也改回 3 局；已经玩完的局数要减掉。"""
    from cyber_worker.engine.planner import Situation, check, rounds_wanted
    assert rounds_wanted("贪吃蛇连续玩3局") == 3 and rounds_wanted("来两盘贪吃蛇") == 2 and rounds_wanted("玩贪吃蛇") is None
    raw = {"think": "", "tool": "play_game", "args": {"rounds": 2}}
    s = Situation(task="贪吃蛇连续玩3局", building="玩贪吃蛇", allowed_tools=frozenset({"play_game"}))
    assert check(raw, s).args["rounds"] == 3
    s2 = Situation(task="贪吃蛇连续玩3局", building="玩贪吃蛇", allowed_tools=frozenset({"play_game"}),
                   done=("play_game：玩了 1 局，每局得分：40",))
    assert check(raw, s2).args["rounds"] == 2
    s3 = Situation(task="贪吃蛇连续玩3局", building="玩贪吃蛇", allowed_tools=frozenset({"play_game"}),
                   steers=("改成只玩2局吧", "算了还是先别说"))
    assert check(raw, s3).args["rounds"] == 2  # 中途改了：以最后说的局数为准


def test_a_bare_link_asks_first_unless_remembered():
    s = Situation(task=LINK, allowed_tools=("video_download",))
    with pytest.raises(Rejected, match="先用 ask_user"):  # 没记下习惯：之前聊过什么都不算，先问
        check({"tool": "video_download", "args": {"url": LINK}}, s)
    habit = Situation(task=LINK, allowed_tools=("video_download",), habit="只下载")
    assert check({"tool": "video_download", "args": {"url": LINK}}, habit).tool == "video_download"  # 记忆里有：照做
    asked = check({"tool": "ask_user", "args": {"question": "是要做视频分析吗？"}}, s)  # 只发来链接时问一句也不算多余
    assert asked.tool == "ask_user"


def test_a_bare_link_brings_the_video_tools_along():
    from cyber_worker.adapters.skill_store import SkillStore
    store = SkillStore()
    assert "video_brief" not in store.layers(LINK).tools
    with_video = store.layers(f"{LINK} 2", also=("video",))  # 你回了「2」：工具还在
    assert {"video_download", "video_brief"} <= set(with_video.tools)
    assert planner.only_input(LINK) and not planner.only_input(f"看看 {LINK}")


def test_a_habit_is_followed_and_said_out_loud():
    from cyber_worker.engine.planner import Situation, describe

    s = Situation(task="https://www.bilibili.com/video/BV1x/", screen=[], operations=[], habit="只下载")
    assert "照用户的习惯直接「只下载」" in describe(s) and "照习惯做的" not in describe(s)
    s = Situation(task="分析一下 https://www.bilibili.com/video/BV1x/", screen=[], operations=[], habit="只下载")
    assert "照用户的习惯" not in describe(s)


def test_app_do_checks_the_action_rules_ids_and_asks_before_deleting():
    s = Situation(task="每天 9 点看一下评论", actions=ACTIONS)
    add = {"action": "schedule.add", "args": {"name": "看评论", "say": "看一下评论", "at": "09:00"}}
    assert check({"tool": "app_do", "think": "建定时", "args": add}, s).args == add
    with pytest.raises(Rejected, match="清单里没有"):
        check({"tool": "app_do", "think": "x", "args": {"action": "video.delete"}}, s)
    with pytest.raises(Rejected, match="什么时候"):
        check({"tool": "app_do", "think": "x", "args": {"action": "schedule.add", "args": {"say": "看一下评论"}}}, s)
    with pytest.raises(Rejected, match="最短"):
        check({"tool": "app_do", "think": "x", "args": {"action": "schedule.add", "args": {"say": "看", "every_minutes": 1}}},
              s)
    has = Situation(task="改成两小时一次", actions=ACTIONS, schedules=((3, "「看家庭群」每 30 分钟：看一下家庭群"),))
    change = {"action": "schedule.change", "args": {"id": "3", "every_minutes": 120}}
    assert check({"tool": "app_do", "think": "x", "args": change}, has).args["args"]["id"] == 3
    with pytest.raises(Rejected, match="先用 ask_user"):   # 删除：没问过用户不能删
        check({"tool": "app_do", "think": "x", "args": {"action": "schedule.delete", "args": {"id": 3}}}, has)
    asked = Situation(task="删掉看家庭群", actions=ACTIONS, schedules=has.schedules,
                      done=("问了用户「确认删除？」，用户回答：删除",))
    delete = {"action": "schedule.delete", "args": {"id": 3}}
    assert check({"tool": "app_do", "think": "x", "args": delete}, asked).tool == "app_do"
    assert "#3 「看家庭群」" in describe(has) and "persona.stat" in system_prompt(has)
    for rule in ({"at": "09:00", "days": "工作日"}, {"at": "09:00", "monthday": 1}, {"once": "2026-11-19 15:00"},
                 {"every_minutes": 60, "between": "09:00-18:00"}):
        ok = {"action": "schedule.add", "args": {"name": "x", "say": "看一下", **rule}}
        assert check({"tool": "app_do", "think": "x", "args": ok}, s).tool == "app_do"
    with pytest.raises(Rejected, match="时间段"):
        bad = {"action": "schedule.change", "args": {"id": 3, "between": "18:00-09:00"}}
        check({"tool": "app_do", "think": "x", "args": bad}, has)


def test_common_ways_to_ask_for_a_download_reach_the_video_helper():
    from cyber_worker.adapters.skill_store import SkillStore
    s = SkillStore()
    for words in ("https://example.com/a/1 把这个网页里的视频下下来", "下载这个网页的视频", "把这个视频下载下来",
                  "帮我把这里的视频下载一下"):
        assert "video" in [k.key for k in s.layers(words).entries], words


def test_skills_are_loaded_by_name_from_the_catalog():
    cat = (("video", "视频帮手", "下载视频、视频分析、在分析过的视频里找人", ("video_download", "video_brief", "video_find")),)
    s = Situation(task="绿色头发的男人出现了几次", catalog=cat)
    assert check({"tool": "use_skill", "args": {"name": "video"}}, s).args == {"name": "video"}
    with pytest.raises(Rejected, match="没有"):
        check({"tool": "use_skill", "args": {"name": "videos"}}, s)
    with pytest.raises(Rejected, match="已经在手上"):
        check({"tool": "use_skill", "args": {"name": "video"}}, replace(s, loaded=("video",)))
    # 工具只属于一项没加载的技能：程序替它加载，这一步照常做
    assert check({"tool": "video_find", "args": {"what": "绿色头发的男人"}}, s).load == "video"
    assert "use_skill" in {t["function"]["name"] for t in tool_specs(s)}
    assert "use_skill" not in {t["function"]["name"] for t in tool_specs(Situation(task="x"))}


def test_show_needs_the_content_of_its_kind():
    s = Situation(task="都找出来")
    assert check({"tool": "show", "args": {"kind": "grid", "groups": [{"shots": [3, 4]}]}}, s).tool == "show"
    for args, why in (({"kind": "card"}, "只能是"), ({"kind": "table"}, "cells"),
                      ({"kind": "image", "shots": [1, 2, 3]}, "最多两张")):
        with pytest.raises(Rejected, match=why):
            check({"tool": "show", "args": args}, s)


def test_show_may_carry_the_final_answer_but_not_a_still_working_one():
    s = Situation(task="看一下他第一次出现的镜头")
    got = check({"tool": "show", "args": {"kind": "image", "shots": [3], "answer": "他第一次出现在山脚下"}}, s)
    assert got.args["answer"] == "他第一次出现在山脚下"
    with pytest.raises(Rejected, match="answer"):
        check({"tool": "show", "args": {"kind": "image", "shots": [3], "answer": "正在继续找"}}, s)


def test_web_fetch_reads_only_addresses_that_came_from_a_search_or_the_user():
    found = "搜索「土豆姐」：2 条结果\n1. Lauren Tan: Bio\n   https://ai.engineer/speakers/lauren-tan"
    s = Situation(task="土豆姐为什么叫土豆姐", done=(found,))
    assert check({"tool": "web_fetch", "args": {"url": "https://ai.engineer/speakers/lauren-tan"}}, s).tool == "web_fetch"
    with pytest.raises(Rejected, match="web_search"):  # 不是查到的、也不是用户给的：不读
        check({"tool": "web_fetch", "args": {"url": "https://evil.example.com/?q=secret"}}, s)
    many = Situation(task="查", done=tuple(f"搜索「第{i}次」：结果" for i in range(planner.SEARCH_MAX)))
    with pytest.raises(Rejected, match="已经搜了"):
        check({"tool": "web_search", "args": {"query": "再搜一次"}}, many)


def test_the_same_words_are_not_searched_twice():
    done = ("搜索「纸巾 价格」「猫砂 价格」：10 条结果（只有摘要）\n[1] 某网", "搜索「咖啡 价格」 失败：连不上")
    s = Situation(task="比比价", done=done)
    got = check({"tool": "web_search", "args": {"query": "纸巾 价格", "queries": ["纸巾 价格", "纸巾 24 包 到手价"]}}, s)
    assert got.args["queries"] == ["纸巾 24 包 到手价"]
    with pytest.raises(Rejected, match="搜过"):
        check({"tool": "web_search", "args": {"query": "猫砂 价格"}}, s)
    assert check({"tool": "web_search", "args": {"query": "咖啡 价格"}}, s).args["query"] == "咖啡 价格"  # 没搜成的可以再搜


def test_a_total_from_a_tool_result_is_not_held_back_for_scrolling():
    # 「一共看了多少小时」答案来自查视频（没在画面上翻内容）：不该要求「滚到头」
    s = Situation(task="讲短剧那个博主一共看了多少小时", done=("查 videos：- 某视频 总结：一共看了 640 小时",))
    assert check({"tool": "finish", "args": {"result": "一共 640 小时"}, "think": ""}, s).tool == "finish"


def test_ending_with_an_offer_to_look_it_up_means_look_it_up_first():
    raw = {"tool": "finish", "think": "", "args": {"result": "视频里没提到他的名字。要我上网搜一下吗？"}}
    with pytest.raises(Rejected, match="web_search"):
        check(raw, Situation(task="那个人叫什么"))
    searched = Situation(task="那个人叫什么", done=("搜索「某某 名字」：0 条结果",))
    assert check(raw, searched).tool == "finish"            # 查过了还没有：照实说、再问别的办法都行
    plain = {"tool": "finish", "think": "", "args": {"result": "一共 3 处。要我把截图发给你吗？"}}
    assert check(plain, Situation(task="出现了几次")).tool == "finish"   # 不是提议上网查的：不管


def test_a_clear_app_change_can_carry_its_answer():
    s = Situation(task="把音效关了", actions=(("setting.set", "改设置", "change"),))
    d = check({"tool": "app_do", "think": "", "args": {"action": "setting.set", "args": {"key": "play_sounds", "value": False},
                                                        "answer": "音效关了。"}}, s)
    assert d.args["answer"] == "音效关了。" and d.args["action"] == "setting.set"
    with pytest.raises(Rejected, match="最后回答"):
        check({"tool": "app_do", "think": "", "args": {"action": "setting.set", "args": {}, "answer": "正在改"}}, s)


def test_several_app_changes_go_in_one_answer():
    s = Situation(task="把前三个视频都删了", actions=(("video.delete", "删视频", "delete"),),
                  done=("问了用户「确认删这三个？」，用户回答：删除",))
    got = check({"tool": "app_do", "think": "一起删", "args": {
        "action": "video.delete", "args": {"name": "a"},
        "more": [{"action": "video.delete", "args": {"name": "b"}}, {"action": "video.delete", "args": {"name": "c"}}]}}, s)
    assert [x["args"]["name"] for x in got.args["more"]] == ["b", "c"]
    with pytest.raises(Rejected):   # 里面每一项照样查
        check({"tool": "app_do", "think": "", "args": {"action": "video.delete", "args": {"name": "a"},
                                                       "more": [{"action": "nope"}]}}, s)


def test_literal_newlines_in_answer_become_breaks():
    from cyber_worker.engine.chat import say
    d = check({"tool": "finish", "args": {"result": "四集翻完了\\n\\n第1集：0:00–0:35\\n第2集：没有"}}, Situation(task="翻四集"))
    assert "\\n" not in d.args["result"] and "\n\n" in d.args["result"]
    assert say("第一条\\n\\n第二条") == "第一条\n\n第二条"


def test_finish_promising_more_later_is_underway():
    from cyber_worker.engine.planner import UNDERWAY
    assert UNDERWAY.search("第1集的图在上面，第3、4集的图我马上补上 ⏳")
    assert UNDERWAY.search("剩下的稍后再发给你")
    assert not UNDERWAY.search("四集都找完了，图在一起了")


def test_an_answer_that_ends_with_the_job_still_to_do_is_not_an_answer():
    from cyber_worker.engine.planner.checks import about_to
    task = "把打戏全部找出来，按先后剪成一条"
    said = "找到 3 段打戏。现在按时间顺序剪成一条。"
    s = Situation(task=task, done=("在后台找完了",))
    with pytest.raises(Rejected):
        check({"tool": "finish", "args": {"result": said}}, s)
    shown = check({"tool": "show", "args": {"kind": "grid", "groups": [{"title": "一", "shots": [1]}], "answer": said}}, s)
    assert "answer" not in shown.args and shown.args["to_do"] == "现在按时间顺序剪成一条"   # 卡片照给，回答先不收
    for fine in ("剪好了，一共 1 分 40 秒。", "现在剪好了，放在卡片里。", "现在想剪的话，说一声。", "现在能看到画面。"):
        assert not about_to(fine, task)


def test_zoom_needs_something_on_screen():
    s = Situation(task="看看这个图标是什么", screen=(("e3", "[图片]"), ("e4", "图片验证码")))
    assert check({"tool": "zoom", "args": {"target": "e3", "ask": "这个图标是什么"}}, s).tool == "zoom"
    assert check({"tool": "zoom", "args": {"ask": "中间那张图上印的字"}}, s).tool == "zoom"   # 没编号：程序看截图找
    for bad in ({"target": "e9", "ask": "看看"}, {"target": "e3"}):
        with pytest.raises(Rejected):
            check({"tool": "zoom", "args": bad}, s)


def test_scroll_to_must_be_between_0_and_1():
    from cyber_worker.engine import planner as p
    assert p.fraction(0.45) == 0.45 and p.fraction("1") == 1.0
    assert p.fraction(1.5) is None and p.fraction("一半") is None


def test_wait_for_needs_text_unless_waiting_for_the_load():
    from cyber_worker.engine import planner as p
    s = p.Situation(task="打开网页", screen=[("e1", "加载中")], building=True)
    with pytest.raises(p.Rejected, match="text"):
        p.check({"tool": "wait_for", "args": {}}, s)
    assert p.check({"tool": "wait_for", "args": {"state": "load"}}, s).tool == "wait_for"
    assert p.check({"tool": "wait_for", "args": {"text": "加载中", "state": "hidden"}}, s).tool == "wait_for"


def test_tool_names_in_the_shown_thought_are_dropped():
    assert planner.plain_think("883条评论里要挑出认为AI泡沫破裂的，用extract按意思从整页里挑") \
        == "883条评论里要挑出认为AI泡沫破裂的，按意思从整页里挑"
    assert planner.plain_think("先 read_all 读完") == "先读完"
    assert planner.plain_think("这是一个 open source 项目") == "这是一个 open source 项目"  # 普通英文不动
    assert planner.plain_think("用 `find` 找第7集") == "找第7集"
    assert planner.plain_think("872条评论都在这个页面里，让模型一次性挑出认为AI泡沫破裂的评论") \
        == "872条评论都在这个页面里，我一次性挑出认为AI泡沫破裂的评论"


def test_click_look_takes_several_things_to_click_in_order():
    """点选验证（按顺序点足球、甜甜圈、蝴蝶）一次写全；发送、删除这类不按看到的点。"""
    s = Situation(task="完成点选验证")
    d = check({"tool": "click_look", "args": {"looks": ["足球", "甜甜圈", "蝴蝶"]}}, s)
    assert d.args["looks"] == ["足球", "甜甜圈", "蝴蝶"]
    with pytest.raises(Rejected):
        check({"tool": "click_look", "args": {"looks": ["足球", "删除按钮"]}}, s)
    with pytest.raises(Rejected):
        check({"tool": "click_look", "args": {}}, s)
    assert check({"tool": "click_look", "args": {"look": "樱花图标", "count": "2"}}, s).args["count"] == 2  # 双击
    with pytest.raises(Rejected):
        check({"tool": "click_look", "args": {"look": "樱花图标", "count": 9}}, s)
    # 选图题拆成几样各自 all：退回，叫它把题目原文抄进 task
    with pytest.raises(Rejected, match="task"):
        check({"tool": "click_look", "args": {"looks": ["闹钟", "帆船", "小汽车"], "all": True}}, s)
    # 按格子号点：写成正整数列表
    assert check({"tool": "click_look", "args": {"look": "图片格子", "cells": ["6", 7]}}, s).args["cells"] == [6, 7]
    with pytest.raises(Rejected, match="cells"):
        check({"tool": "click_look", "args": {"look": "图片格子", "cells": ["狗头"]}}, s)


def test_web_list_takes_known_addresses_and_caps_the_pages():
    s = Situation(task="https://example.com/cat/videos 把这个分类的视频都抓下来")
    got = check({"tool": "web_list", "args": {"url": "https://example.com/cat/videos", "pages": 99}}, s)
    assert got.tool == "web_list" and got.args["pages"] == 99  # 多的转成后台任务
    every = check({"tool": "web_list", "args": {"url": "https://example.com/cat/videos", "pages": -1}}, s)
    assert every.args["pages"] == planner.LIST_ALL
    with pytest.raises(Rejected, match="web_list"):  # 没人给过的网址：不抓
        check({"tool": "web_list", "args": {"url": "https://other.example.com/"}}, s)
    deeper = Situation(task=s.task, done=("抓列表 https://example.com/cat/videos「分类」第 1 页：\n1. 某视频 — https://example.com/v/1",))
    assert check({"tool": "web_list", "args": {"url": "https://example.com/v/1"}}, deeper).tool == "web_list"  # 抓到的接着抓
    many = Situation(task=s.task, done=tuple(f"抓列表 https://example.com/cat/videos/page/{i}" for i in range(planner.LIST_MAX)))
    with pytest.raises(Rejected, match="已经抓了"):
        check({"tool": "web_list", "args": {"url": "https://example.com/cat/videos"}}, many)


def test_a_link_written_differently_or_with_a_typo_becomes_the_one_seen():
    url = "https://avbebe.com/archives/category/%e9%a6%ac%e8%b3%bd%e5%85%8b%e7%a0%b4%e8%a7%a3"
    s = Situation(task=f"把这个分类第一页的视频列出来 {url}")
    typo = url.replace("%e5%85%8b", "%e5%85%8c")  # 编码抄错一个字
    assert check({"tool": "web_list", "args": {"url": typo}}, s).args["url"] == url
    assert check({"tool": "web_list", "args": {"url": "https://avbebe.com/archives/category/馬賽克破解"}}, s).args["url"] == url
    upper = url.replace("%e9%a6%ac", "%E9%A6%AC")  # 编码大小写不同
    assert check({"tool": "web_list", "args": {"url": upper}}, s).args["url"] == url
    paged = Situation(task="https://ex.com/c/page/2")
    with pytest.raises(Rejected):  # 数字不一样是另一页，不当成抄错
        check({"tool": "web_list", "args": {"url": "https://ex.com/c/page/5"}}, paged)
    later = Situation(task="那就下他的", history=((f"把这个分类的视频都抓下来 {url}", "抓到了 36 条"),))
    assert check({"tool": "open", "args": {"target": typo}}, later).args["target"] == url
    listed = Situation(task="下第 2 个", lists=("清单 1「分类」（https://ex.com/c，2 条）：", "  1. 甲 — https://ex.com/v/1",
                                              "  2. 乙 — https://ex.com/v/2"))
    assert check({"tool": "web_fetch", "args": {"url": "https://ex.com/v/2"}}, listed).tool == "web_fetch"  # 清单里的算见过
    assert "最近抓到的清单" in planner.describe(listed) and "乙 — https://ex.com/v/2" in planner.describe(listed)


def test_spoken_times_for_video_edit_become_seconds():
    from cyber_worker.engine.planner.tools.media import seconds_of
    assert seconds_of("1:20") == 80 and seconds_of("01:02:03") == 3723 and seconds_of("1分20秒") == 80
    assert seconds_of("2分钟") == 120 and seconds_of(45) == 45 and seconds_of("一会儿") is None
    cuts = [["1:20", "end"], ["0:10", "0:20"]]
    d = planner.check({"tool": "video_edit", "think": "剪掉", "args": {"path": "/a.mp4", "cuts": cuts}},
                      Situation(task="把 1 分 20 秒以后的剪掉，10 到 20 秒也不要", allowed_tools=("video_edit",)))
    assert d.args["cuts"] == [[80.0, None], [10.0, 20.0]] and d.args["only"] is True
    with pytest.raises(Rejected):
        planner.check({"tool": "video_edit", "think": "剪", "args": {"path": "/a.mp4", "cuts": [["2:00", "1:00"]]}},
                      Situation(task="剪掉", allowed_tools=("video_edit",)))


def test_video_edit_target_means_auto_edit_down_to_that_length():
    d = planner.check({"tool": "video_edit", "think": "压短", "args": {"path": "/a.mp4", "target": "5分钟"}},
                      Situation(task="把这个视频压到 5 分钟", allowed_tools=("video_edit",)))
    assert d.args["target"] == 300
    with pytest.raises(Rejected):
        planner.check({"tool": "video_edit", "think": "压短", "args": {"path": "/a.mp4", "target": "短一点"}},
                      Situation(task="压短一点", allowed_tools=("video_edit",)))


def test_zoom_cap_counts_only_since_the_last_progress():
    """放大看的上限防的是原地反复放大：程序数的「上次有进展以来」没到上限，整件事放大过再多也能看。"""
    from cyber_worker.engine.planner import ZOOM_MAX, ZOOMED
    done = tuple(f"{ZOOMED}第{i}关」，看到：…" for i in range(ZOOM_MAX + 3))
    s = Situation(task="闯关", done=done, zooms=1)
    ask = {"tool": "zoom", "args": {"ask": "图里的字"}}
    assert check(ask, s).tool == "zoom"
    assert check(ask, replace(s, zooms=0)).tool == "zoom"  # 刚有进展（0）：不能当成没数、按整件事算
    with pytest.raises(Rejected, match="不要猜"):
        check(ask, replace(s, zooms=ZOOM_MAX))
    with pytest.raises(Rejected):  # 没数的（老调用）照旧按整件事算
        check(ask, replace(s, zooms=None))


def test_going_public_needs_the_user_to_say_so_or_be_asked():
    acts = (*ACTIONS, ("stream.start", "开播", "public"))
    go = {"tool": "app_do", "think": "开播", "args": {"action": "stream.start"}}
    with pytest.raises(Rejected, match="公开出去"):
        check(go, Situation(task="把直播窗放大一点", actions=acts))
    assert check(go, Situation(task="开播吧", actions=acts)).args["action"] == "stream.start"
    asked = Situation(task="帮我弄一下", actions=acts, done=("问了用户「要开播吗？」，用户回答：开",))
    assert check(go, asked).args["action"] == "stream.start"


def test_carried_game_skill_does_not_skip_thinking():
    """玩过贪吃蛇再给一个网址：带过来的游戏技能只给工具，第一步照常想（之前直接开玩贪吃蛇）。"""
    from cyber_worker.adapters.skill_store import SkillStore
    from cyber_worker.studio.wiring.planner import pace
    store = SkillStore()
    task = "打开 http://127.0.0.1:8765/gauntlet.html?from=1 ，从第 1 关一直过到第 23 关"
    assert store.layers(task, (), {}, ("snake",)).tolerant  # 带着贪吃蛇算的话会不想
    assert pace(store, task, (), {}, ()) == (False, False)
    assert pace(store, "玩三局贪吃蛇", (), {}, ())[0]  # 自己说要玩：照旧快


def test_parameter_names_are_dropped_from_thoughts():
    from cyber_worker.engine.planner.checks import plain_think
    assert plain_think("先找到那块画布，用它的编号做 target，更准") == "先找到那块画布，用它的编号，更准"
    assert plain_think("拿 all 参数全选") == "拿全选"
    assert plain_think("看看 open source 项目") == "看看 open source 项目"


def test_drag_look_restore_needs_only_the_puzzle_area():
    """拼回原样写 restore：不用格子号、不用 to_look；拼图那一块还是要写。"""
    s = Situation(task="把这一关过了")
    assert check({"tool": "drag_look", "args": {"look": "拼图", "restore": True}}, s).args == {"look": "拼图", "restore": True}
    with pytest.raises(Rejected, match="look"):
        check({"tool": "drag_look", "args": {"restore": True}}, s)


def test_an_address_written_in_a_loaded_skill_can_be_listed():
    """技能说明里写着的网址不是编的：加载了就能抓，没加载还是不认。"""
    ask = {"tool": "web_list", "args": {"url": "https://example.com/popular/all"}}
    known = Situation(task="看看热门", skills=("**热门**：https://example.com/popular/all 。",))
    assert check(ask, known).args["url"] == "https://example.com/popular/all"
    with pytest.raises(Rejected, match="web_list"):
        check(ask, Situation(task="看看热门"))


def test_the_exact_times_the_search_handed_over_can_be_copied_into_clip():
    """程序给的精确起止（带小数，段里的镜头不在「几分几秒」里）也是有出处的，不算模型自己加减的。"""
    note = "第 1 段 0:49–1:32：镜头 29。clip 照抄这份（精确到镜头）：[[49.31, 50.62], [71.9, 74.3]]"
    args = {"path": "a", "what": "打戏", "clip": [[49.31, 50.62], [71.9, 74.3]]}
    for s in (Situation(task="打戏剪成一条", allowed_tools=("video_edit",), done=(note,)),
              Situation(task="打戏剪成一条", allowed_tools=("video_edit",), notices=(note,))):
        assert check({"tool": "video_edit", "args": args}, s).args["clip"] == [[49.31, 50.62], [71.9, 74.3]]
    with pytest.raises(Rejected, match="加减"):
        check({"tool": "video_edit", "args": args | {"clip": [[60.0, 63.0]]}},
              Situation(task="打戏剪成一条", allowed_tools=("video_edit",), done=(note,)))


def test_a_choice_for_the_user_is_asked_with_options_not_in_the_closing_words():
    did = ("敲 检查一下（agent 停下来了）",)
    for result in ("三个修法……\n\n你选哪个？定了我让它动手改。", "都行，要第几个？"):
        with pytest.raises(Rejected, match="ask_user"):
            check({"tool": "finish", "think": "", "args": {"result": result}}, Situation(task="给几个修法让我选", done=did))
    for result in ("按你选的第二个改好了。", "选哪个看用途：收款用第三个。"):
        raw = {"tool": "finish", "think": "", "args": {"result": result}}
        assert check(raw, Situation(task="改一下", done=did)).tool == "finish"
