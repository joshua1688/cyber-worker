"""控制器的调试日志翻成玩家看得懂的字幕。"""

from cyber_worker.game.plain import plain


def test_debug_lines_become_plain_words():
    assert plain("游戏区域 (18, 171, 454, 191)") == "找到游戏画面了"
    assert plain("  模型（3.4 秒）：紫色石头 → 障碍") == "看着像：「紫色石头」是挡路的"
    assert plain("记忆里有：黑洞 → 危险（模型猜的）") == "我猜「黑洞」碰了会死"
    assert plain("记忆里有：苹果 → 奖励（你定的）") == "你说过「苹果」是能吃的"
    assert plain("世界模型：659 条经历，后台开始学 / 修") == "边玩边琢磨这游戏的规律"
    assert plain("第 2 局结束：走了 271 步，得分 28，进展 28（找到我：{'样子': 682}）") == "第 2 局结束，得了 28 分"
    seen = "模型观察（16.2 秒）：其他，玩法=格子里走动，实时=True，目标：吃苹果变长，避开墙壁"
    assert plain(seen).startswith("看懂了：吃苹果变长")


def test_internals_are_not_shown():
    for line in ("格子对齐：按蛇头（284, 246）对齐，区域 (12, 70, 588, 518)，一格 32 像素",
                 "世界模型：还没学，先用手写的前向模型；已有 367 条经历",
                 "HUD 解析一共认了 229 次字",
                 "记忆里有：背景/文字 → 奖励（亲身碰过）",   # 背景不值得一提
                 "随便一句没见过的日志"):
        assert plain(line) is None


def test_waiting_and_remembering_are_said():
    assert "先不动手" in plain("开局：请模型看懂玩法")
    assert plain("记得这个游戏怎么玩：格子里走动，目标：吃苹果变长") == "玩过这个，记得怎么玩：吃苹果变长"
    assert plain("模型（2.1 秒）：黑洞 → 陷阱") == "看着像：「黑洞」碰了会死"   # 细分类也说成大白话


def test_scoring_and_dying_use_each_things_own_verb():
    from cyber_worker.game.plain import tagged
    assert plain("分数涨了 1（现在 12）：记给 苹果｜吃到") == "吃到「苹果」，+1（现在 12 分）"
    assert plain("这局没命了：碰到 黑洞｜掉进") == "掉进「黑洞」，这局输了"
    assert plain("这局没命了：碰到 紫色石头｜") == "碰到「紫色石头」，这局输了"      # 没给说法：碰到
    assert plain("分数涨了 1（现在 2）：记给 背景/文字｜") == "+1（现在 2 分）"     # 认不准的不说名字
    assert plain("这局没命了：碰到 ｜") == "这局输了"
    got = tagged("分数涨了 1（现在 12）：记给 苹果｜吃到")
    assert got["moment"] == "got" and got["short"] == "苹果 +1（12）"
    assert tagged("第 2 局结束：走了 271 步，得分 28")["moment"] == "round"
    assert tagged("游戏区域 (1, 2, 3, 4)") == {"say": "找到游戏画面了"}             # 不是场合：不加口气


def test_highlights_are_moments_the_page_can_voice():
    from cyber_worker.game.plain import tagged
    best = tagged("高光：破纪录 36（以前 35）")
    assert best == {"say": "破纪录了！36 分（以前最高 35）", "moment": "best", "short": "新纪录 36"}
    assert tagged("高光：开张（现在 1）")["moment"] == "first"
    assert tagged("高光：连着拿了 3 次（现在 20）")["moment"] == "streak"
    assert tagged("高光：差一点破纪录 30（最高 35）")["moment"] == "near"
    assert tagged("高光：连着输了 2 局")["moment"] == "losing"
    assert tagged("高光：全部打完 3 局，最高 43")["say"] == "3 局打完，最高 43 分"
    assert tagged("控制器：60 步没得分，原因自己算得出")["moment"] == "dry"


def test_scores_with_decimals_still_make_captions():
    assert plain("分数涨了 1.0（现在 4.0）：记给 苹果｜吃到") == "吃到「苹果」，+1（现在 4 分）"
    assert plain("高光：开张（现在 1.0）") == "开张了（现在 1 分）"


def test_big_gain_is_a_highlight_in_any_game():
    """一次得分比这一局平常的大得多（≥3 倍且 ≥3 分，先攒够 5 次）才算大爆发；平常的 +1、+2 不算。"""
    from cyber_worker.game.entity_model import EntityModel
    from cyber_worker.game.plain import tagged
    m = EntityModel.__new__(EntityModel)
    m.log, m.echo, m.clock = [], None, 0
    m.new_round(None)
    m._first_said = True
    for i, d in enumerate([1, 1, 2, 1, 1, 2, 10]):
        m.clock += 100                                      # 隔得远，不算连拿
        m._highlights(i + 1, d)
    assert [x for x in m.log if x.startswith("高光：一下拿了")] == ["高光：一下拿了 10 分（现在 7）"]
    assert tagged("高光：一下拿了 10 分（现在 7）")["moment"] == "big"
