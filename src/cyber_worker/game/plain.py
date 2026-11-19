"""控制器边玩边说的话 → 给玩家看的大白话（直播字幕、步骤里的「想」）。

控制器的 say() 是调试日志（世界模型、HUD、坐标、几秒……），整份留在 user_data/game/tmp/play-*.log。
页面上只放玩家一看就懂的几类：认出了什么、记得什么、学到了什么、卡住了怎么办。
认不出的一律不显示（返回 None），宁可少说，不把术语端给用户。
"""

from __future__ import annotations

import re

from cyber_worker.engine.things import DETAIL

# 记忆里的五类 → 口语
_KIND = {"奖励": "能吃的", "障碍": "挡路的", "危险": "碰了会死", "敌人": "敌人", "没用的": None, "空地": None}
_NOTHING = ("背景", "文字", "空地")  # 叫这些名字的东西不值得一提


FALLBACK_VERB = "碰到"  # 模型没给这样东西的说法：「碰到」和什么都搭得上


def _named(name: str) -> str:
    """值得说出来的名字；背景、文字这种不说。"""
    name = (name or "").strip()
    return "" if not name or any(w in name for w in _NOTHING) else f"「{name}」"


# 游戏里的几个场合（moment）：页面按人格给这几句加口气（个性的话不提东西、不重复动词，所以哪个游戏都搭得上）。
# short：话少、高冷的人格用的精简版
# 场合还带上拆开的事实（what 名字、verb 它自己的动词、d 加了几分、score 现在几分）：页面拿它们换着句式说，不老是同一句
def _got(m) -> dict:
    d, score, what, verb = _num(m[1]), _num(m[2]), _named(m[3]), (m[4] or "").strip()
    facts = {"d": d, "score": score, "what": what, "verb": verb}
    if not what:
        return {"say": f"+{d}（现在 {score} 分）", "moment": "got", "short": f"+{d}（{score}）", **facts}
    return {"say": f"{verb or FALLBACK_VERB}{what}，+{d}（现在 {score} 分）", "moment": "got", "short": f"{what[1:-1]} +{d}（{score}）", **facts}


def _died(m) -> dict:
    what, verb = _named(m[1]), (m[2] or "").strip()
    facts = {"what": what, "verb": verb}
    if not what:
        return {"say": "这局输了", "moment": "died", "short": "输了", **facts}
    return {"say": f"{verb or FALLBACK_VERB}{what}，这局输了", "moment": "died", "short": f"{what[1:-1]}。输了", **facts}


def _perk(m) -> dict | None:
    what = _named(m[1])
    return {"say": f"原来{what}有好处", "moment": "perk", "short": f"{what[1:-1]}，有用"} if what else None


def _num(x: str) -> str:
    """分数可能是 3.0、2.5：整数就去掉 .0。"""
    try:
        return f"{float(x):g}"
    except ValueError:
        return x


def _moment(moment, say, short):
    def make(m):
        g = [_num(x) for x in m.groups()]
        return {"say": say.format(*g), "moment": moment, "short": short.format(*g)}
    return make


def _round(m) -> dict:
    n, score = m[1], _num(m[2])
    return {"say": f"第 {n} 局结束，得了 {score} 分", "moment": "round", "short": f"第 {n} 局，{score} 分", "n": n, "score": score}


def _thing(name: str, kind: str) -> str | None:
    """「苹果」是能吃的；没名字或说的是背景就不提。"""
    say = _KIND.get(DETAIL.get(kind, kind), kind)  # 陷阱、子弹、门这类细分：先归到五类再说
    if not say or not name or any(w in name for w in _NOTHING):
        return None
    return f"「{name}」是{say}" if say != "碰了会死" else f"「{name}」碰了会死"


_RULES: list[tuple[re.Pattern, object]] = [
    (re.compile(r"^游戏区域"), "找到游戏画面了"),
    (re.compile(r"^记得这个游戏怎么玩：[^，]*，目标：(.+)$"), lambda m: f"玩过这个，记得怎么玩：{m[1][:40]}"),
    (re.compile(r"^记得这个游戏怎么玩"), "玩过这个，记得怎么玩"),
    (re.compile(r"^开局：请模型看懂玩法"), "先看看这个游戏怎么玩，要等十几二十秒，这会儿先不动手"),
    (re.compile(r"^这个游戏第一次玩"), "第一次玩这个游戏，先摸摸门道"),
    (re.compile(r"^控制器验证：按 .+ 有反应"), "试按了一下，认出哪个是我了"),
    (re.compile(r"^按 .+ 没反应，换一套试"), "这几个键没反应，换几个键试试"),
    (re.compile(r"^没认出怎么操作"), "没弄明白怎么操作"),
    (re.compile(r"^这一局换了样子"), "这局样子变了，重新认一下哪个是我"),
    (re.compile(r"^认出新的「我」"), "重新认出我了"),
    (re.compile(r"^模型观察.*?目标：([^，。；]+(?:，[^，。；=]+)*)"), lambda m: f"看懂了：{m[1][:40]}"),
    (re.compile(r"^模型观察"), "看了看画面，弄懂怎么玩了"),
    (re.compile(r"^什么算好："), "目标：分越高越好"),
    (re.compile(r"^HUD 解析：找到"), "认出画面上的分数了"),
    (re.compile(r"^记忆里有 \d+ 条规律"), "照上次学会的玩法来"),
    (re.compile(r"^记忆里有：(.*?) → (\S+?)（(.+?)）$"),
     lambda m: (t := _thing(m[1], m[2])) and {"你定的": f"你说过{t}", "亲身碰过": f"记得{t}"}.get(m[3], f"我猜{t}")),
    (re.compile(r"^问模型：(\d+) 种新东西"), lambda m: f"看到 {m[1]} 样没见过的东西，想想是什么"),
    (re.compile(r"^模型（[\d.]+ 秒）：(.+?) → (\S+)$"), lambda m: (t := _thing(m[1], m[2])) and f"看着像：{t}"),
    (re.compile(r"^规则确认了"), {"say": "哪些能吃、哪些要躲，都弄清楚了，开始", "moment": "start", "short": "开始"}),
    (re.compile(r"^保命中"), {"say": "还没摸清规则，先挑安全的路走", "moment": "start", "short": "开始，先保命"}),
    (re.compile(r"^模型说「(.+?)」是(\S+?)，亲身碰过是(\S+?)："),
     lambda m: (t := _thing(m[1], m[3])) and f"碰了才知道，{t}"),
    (re.compile(r"^「(.+?)」你定的是(\S+?)，这次碰的结果像(\S+?)："),
     lambda m: (t := _named(m[1])) and f"{t}你说是{m[2]}，这次碰了像{m[3]}，还是听你的"),
    (re.compile(r"^你在记忆里改了：(.+?) → (\S+?)，"), lambda m: (t := _thing(m[1], m[2])) and f"收到，{t}"),
    (re.compile(r"^控制器发现没有进展|^控制器：\d+ 步没得分|^一直没得分"),
     {"say": "好一阵没得分了，想想办法", "moment": "dry", "short": "没分"}),
    (re.compile(r"^什么算好对不上"), "玩下来和想的不一样，重新想想怎么才算得分"),
    (re.compile(r"^模型看了整个画面"), "看了看整个画面，换个打法"),
    (re.compile(r"^按模型说的：这局没救了"), "这局没救了，重开"),
    (re.compile(r"^世界模型：\d+ 条经历，后台开始学"), "边玩边琢磨这游戏的规律"),
    (re.compile(r"^世界模型：用学出来的"), "用琢磨出来的规律玩"),
    (re.compile(r"^第 (\d+) 局(?:结束)?：(?:走了 \d+ 步，)?得分 (-?[\d.]+)"), _round),
    # 高光时刻：控制器按分数、局数自己算出来的（不问模型），页面一定加口气
    (re.compile(r"^高光：开张（现在 (-?[\d.]+)）"), _moment("first", "开张了（现在 {0} 分）", "开张")),
    (re.compile(r"^高光：破纪录 (-?[\d.]+)（以前 (-?[\d.]+)）"), _moment("best", "破纪录了！{0} 分（以前最高 {1}）", "新纪录 {0}")),
    (re.compile(r"^高光：连着拿了 (\d+) 次（现在 (-?[\d.]+)）"),
     lambda m: _moment("streak", "连着拿了 {0} 次（现在 {1} 分）", "{0} 连")(m) | {"n": m[1]}),
    (re.compile(r"^高光：一下拿了 (-?[\d.]+) 分（现在 (-?[\d.]+)）"), _moment("big", "一下拿了 {0} 分！（现在 {1} 分）", "+{0}")),
    (re.compile(r"^高光：差一点破纪录 (-?[\d.]+)（最高 (-?[\d.]+)）"), _moment("near", "差一点破纪录：{0} 分，最高 {1}", "{0}，差一点")),
    (re.compile(r"^高光：连着输了 (\d+) 局"), _moment("losing", "连着输了 {0} 局", "连输 {0}")),
    (re.compile(r"^高光：全部打完 (\d+) 局，最高 (-?[\d.]+)"), _moment("done", "{0} 局打完，最高 {1} 分", "打完，最高 {1}")),
    (re.compile(r"^分数涨了 ([\d.]+)（现在 (-?[\d.]+)）：记给 ?([^｜]*)｜?(.*)$"), _got),
    (re.compile(r"^这局没命了：碰到 ?([^｜]*)｜?(.*)$"), _died),
    (re.compile(r"^碰过「(.+?)」以后 .*有延后的好处"), _perk),
    (re.compile(r"^记下 (\d+) 种东西"), lambda m: f"把认出来的 {m[1]} 样东西记下了"),
]


def tagged(text: str) -> dict | None:
    """一句调试日志 → {"say": 大白话, "moment": 场合（可无）, "short": 精简版（可无）}；不该给玩家看的返回 None。"""
    line = text.strip()
    for pat, out in _RULES:
        if m := pat.match(line):
            got = out(m) if callable(out) else out
            if not got:
                return None
            return got if isinstance(got, dict) else {"say": got}
    return None


def plain(text: str) -> str | None:
    """一句调试日志 → 一句大白话；不该给玩家看的返回 None。"""
    got = tagged(text)
    return got["say"] if got else None
