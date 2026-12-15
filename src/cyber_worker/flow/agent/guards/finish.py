"""交差前核对：画面上还写着没做完、说「在下面」却什么都没给、数字没读过。"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from cyber_worker.engine import cite, growth, planner

_NUMBER = re.compile(r"\d[\d,.]*\d|\d{2,}")


# 列表的序号（行首「14.」「14、」「14）」、「第 14 条」）是回答自己编的号，不是从页面上读来的数
_ORDINAL = re.compile(r"(?m)^[ \t>*\-]*\d+\s*[.、)）:：](?!\d)|第\s*\d+\s*[条项点个]")


# 回答指着别处：「都在下面」「如下」「往上翻」「👇」
_POINTS = re.compile(r"(?:在|见|列在|放在|写在|附在|往)(?:下面|下方|下边|上面|上方|上边|上翻)|如下[:：]?\s*$|👇|⬇️")


_CLICK_HINT = re.compile(r"点(?:一下|开)?(?:标题|链接|网址|卡片|这里|上面|下面)"
                         r"(?:就|即可|就能|就可以)?(?:能|可以)?(?:打开|看到?|跳过去)")


_CLAUSE = re.compile(r"[^，,。！？!?；;\n]+[，,。！？!?；;]?|\n")


def drop_pointers(answer: str) -> str:
    """回答后面跟着卡片时，去掉指位置的小句（「列在上面了」「点标题就能打开」）：卡片放在哪、怎么点是页面的事，
    模型常说错（卡片其实在回答下面，标题也不能点）。去完什么都不剩就原样返回。"""
    kept = [c for c in _CLAUSE.findall(answer) if c == "\n" or not (_POINTS.search(c) or _CLICK_HINT.search(c))]
    out = "".join(kept).strip()
    if not out:
        return answer
    return re.sub(r"[，,；;]$", "。", out)


def gives_nothing(answer: str) -> bool:
    """回答说内容在上面 / 下面，自己又只有一两行：东西没给出来。"""
    lines = [x for x in answer.splitlines() if x.strip()]
    return bool(_POINTS.search(answer)) and len(lines) < 3


def unseen_numbers(answer: str, read: list[str]) -> list[str]:
    """回答里的数（两位以上）在读到的内容里有没有。算出来的结果要显示在屏幕上才算。列表序号不算。"""
    material = "".join(read).replace(",", "").replace(" ", "")
    return [n for n in dict.fromkeys(_NUMBER.findall(_ORDINAL.sub(" ", answer))) if n.replace(",", "") not in material]


# 说做完了：画面上却还写着「还空着 10 格」「剩余 3 个」—— 没做完就交差，比做不成还糟
_DONE_CLAIM = re.compile(r"(?:都|全|已经?|已)(?:部|都)?(?:完成|做完|填完|填好|拼好|走完|处理完|搞定)"
                         r"|全部正确|全对|通关|完成了|做完了|填完了|拼好了")


# 「还剩 3 条命」「还有 2 次机会」是剩下的本钱（游戏的命、机会、血），不是没做完的活
_RESOURCE = r"(?!\s*(?:命|生命|条命|机会|血|滴血|颗心|心|金币|钱))"
_LEFT = re.compile(r"(?:还|仍|尚)(?:有|剩|空着|差|没\S{0,2}|未\S{0,2})?\s*(\d+)\s*(?:格|个|步|处|项|题|条|张|关|块|次)"
                   + _RESOURCE
                   + r"|(?:剩余|剩下|未完成|待完成)[：:\s]*(\d+)" + r"(?!\s*(?:条|次|颗|滴)?\s*(?:命|生命|机会|血|心))")


_FINISHED = re.compile(r"你赢了|完成[！!了]|已完成|通关|全部正确|胜利|大功告成")


def left_on_screen(answer: str, screen: list[str]) -> str:
    """要交差了，画面上却还写着没做完的数（大于 0）：返回那段字，好告诉模型。
    说了「做完了」的一定要核对；没说也核对（回答只有几个字、像「占位」这样的也算交差）。"""
    del answer  # 只要是交差（finish）就核对；照实说没做完的该用 fail
    if any(_FINISHED.search(text) for text in screen):  # 画面上已经写着做成了（「你赢了！」）：「还剩 5 张」是对手的，不是没做完
        return ""
    for text in screen:
        for m in _LEFT.finditer(text):
            if int(m.group(1) or m.group(2)) > 0:
                return m.group(0).strip()
    return ""


# 把剩下的交给用户自己做：「你接着玩吧」「轮到你了」
_HAND_OVER = re.compile(r"你(?:就|可以|再)?(?:接着|继续|自己|来)(?:玩|打|用|操作|下|出牌|弄)|交给你|轮到你")
HANDED_OVER = ("借来的窗口这件事做完还留在直播窗里，用户的屏幕上没有它，没法照你说的接着玩 / 用。"
               "要交给用户自己来，就告诉他：说「还给我」或者点直播窗上的「我来操作」，窗口就回到他的屏幕上")
_COUNTED = re.compile(r"一共读到 (\d+) 段")


_TOTAL = re.compile(r"(?:一共|总共|共计|共有|全部|所有|共)\s*(\d+)\s*(?:条|个|篇|则|楼)")


_YOUR_SCREEN = re.compile(r"\b(?:your|you're|you)\b|你的|您的", re.I)  # 画面上对操作的人说的话
_YOUR_ANSWER = re.compile(r"(?:你|您)的\s*[^，。,.；;\s]{1,8}")  # 「你的 IQ」中间常带空格


def borrowed_you(answer: str, screen: list[str]) -> str:
    """交差的话里有「你的……」，而这次画面上有对操作的人说的「你 / Your」：多半是照搬了画面上的话（人称没换），
    返回那几个字；没有返回空。真的是说用户自己的东西时模型可以坚持，只退回一次。"""
    hit = _YOUR_ANSWER.search(answer)
    if not hit or not any(_YOUR_SCREEN.search(x or "") for x in screen):
        return ""
    return hit.group(0)


SAME_ANSWER = 0.85  # 和以前某次回答像到这个程度：多半是照抄了历史里的旧回答


def repeated_answer(answer: str, earlier: list[str]) -> bool:
    """这次的回答和以前某次回答几乎一样（够长才算，「好了」「做完了」不算）。"""
    a = " ".join(answer.split())
    if len(a) < 30:
        return False
    # 历史里的回答后面接着「（给用户看了一张卡片…）」：只拿开头同样长的一段比
    return any(SequenceMatcher(None, a, " ".join(e.split())[:len(a) + 10], autojunk=False).ratio() >= SAME_ANSWER
               for e in earlier if e and len(e) >= 30)


_API_TOTAL = re.compile(r"接口说一共 (\d+) 条")
LOGIN_MARK = "要登录才能看更多"  # tools/network.LOGIN_ASK 的开头
LOGIN_CLAIM = re.compile(r"(要|需要|得|必须)(先)?登录|登录(后|以后|了)?才(能|可以)|不登录(只能|看不到|就)|没登录(只能|看不到)")


LOGIN_WALL = re.compile(r"登录后|登录(查看|看|才|即可|以|继续|解锁)|请(先)?登录|(需要|要|须|必须)(先)?登录|未登录|没登录|"
                        r"log ?in to|sign ?in to|please (log|sign) ?in|login required|" + LOGIN_MARK, re.I)


def unfounded_login(answer: str, evidence: list[str]) -> bool:
    """回答说要登录才能看，可这件事里画面、工具结果、问过的话都没有挡人的说法（页面角上的「登录」按钮不算）：
    是模型自己猜的原因。"""
    return bool(LOGIN_CLAIM.search(answer)) and not any(LOGIN_WALL.search(x) for x in evidence)


def before_finish(rt, c, marked: str, answer: str) -> str | None:
    """交差前核对（output guardrail）：哪里不对就返回一句交回模型，没问题返回 None。
    除了「还没操作过」，每样只退回一次（TaskState.first），模型坚持就放行。顺序和以前一样。"""
    run, st, seen = c.run, c.task, c.seen
    done, steers, viewed = st.done, st.steers, st.viewed
    if st.building and st.ready and not st.rec.steps and not st.acted:  # 程序可能还留着上次的内容（计算器留着上次的结果）
        st.acted = True
        return ("这次还没有操作过，画面上的内容可能是上次留下的，不算这次的结果。"
                "用户要算、要查的要真的操作；只是让你打开程序就再 finish 一次")
    if back := st.ignored_pick(len(run.steps)):  # 用户选了推荐的做法，一步没做就交差
        return back
    evidence = [*done, *(t for _, t in seen), *viewed, *(str(t.get("q") or "") for t in getattr(run, "talk", []))]
    if unfounded_login(answer, evidence) and st.first("login_claim"):
        return ("回答里说要登录才能看，可这件事里画面上没写、网站接口也没说要登录。"
                "照实说读到了多少；为什么只有这些不知道就别猜原因")
    asked = any("登录" in str(t.get("q") or "") for t in getattr(run, "talk", []))
    # 读的时候发现要登录才能看全（工具报的，或画面上写着、回答里说了），还没问用户就交差：退回一次
    walled = LOGIN_CLAIM.search(answer) and not unfounded_login(answer, evidence)  # 有依据的才算
    if (any(LOGIN_MARK in x for x in done) or walled) and not asked and st.first("login"):
        return ("要登录才能看全，还没问用户。先 ask_user 问要不要登录（扫码登录 / 账号密码 / 不用了），"
                "登录好以后 read_all 写 more: true 接着读；用户说不用了再照实交差，不要只在回答里说「你说一声我就去登」")
    tried = any(x.failed for x in run.steps) or any(x.startswith("回放流程") and "失败" in x for x in done)
    # 按下去了不等于做成：画面没变的几下不算（和修为的难度一个算法）
    if run.task and tried and not growth.difficulty(growth.Work(asks=run.asks)) and st.first("nothing_done"):
        return ("提醒：这件事里动手的每一步都没成功，你还什么都没做成。画面上看到的结果可能是上一次留下的，"
                "不能当成这次的：自己动手做一遍，看到这次做出来的结果再交差；做不了、或者用户说不用做了 / 他自己来，"
                "就用 fail 照实说")
    if (getattr(run, "feed", None) or any(planner.DATA_OPEN in x for x in done)) and repeated_answer(
            answer, [said for _you, said in rt._history]) and st.first("repeated"):  # 这次读了新内容，回答却和以前的一样
        return ("这个回答和以前某次的回答几乎一字不差，可这次读到的内容是新的。"
                "照这次读到的内容重新写（名字、说了什么都从这次读到的里面来），不要沿用以前的回答")
    read = [run.text, *steers, *done, *(t for _, t in seen), *viewed, *(x for p in rt._history for x in p)]
    left = left_on_screen(answer, [t for _, t in seen])
    if left and st.first("unfinished"):  # 要交差了，画面上还写着没做完：退回一次
        claimed = "你说做完了，可" if _DONE_CLAIM.search(answer) else ""
        return (f"{claimed}画面上还写着「{left}」，说明还没做完。"
                "用户要你做完就接着做，做不完就用 fail 照实说做到哪了；用户只是让你看一看，就照实回答再 finish")
    attached = c.args.get("attach") == "found" and run.found  # 找到的原文由程序接在回答后面
    if not run.cards and not attached and gives_nothing(answer) and st.first("pointed"):  # 说「都在下面」，可什么都没给
        return ("回答里说东西在上面 / 下面，可这件事里还没给用户看任何东西（用户只看得到你的回答和卡片，"
                "看不到工具交给你的内容）。一条条的、分组的、东西多的用 show 给他看"
                "（抓到的清单用 list + links），只有几句话就直接写进回答")
    unseen = unseen_numbers(answer, read)
    if unseen:  # 分析过的视频的名字和总结也给模型看过（视频清单）：从那里答的数不算编的
        unseen = unseen_numbers(answer, [*read, *rt._video_facts()])
    if unseen and st.first("checked"):  # 交出之前核对一次：数字要是真读到的
        return f"回答里的 {'、'.join(unseen)} 在这次读到的内容里没有。再看一眼；还确认不了就照实说确认不了"
    why = cite.problem(marked, run.sources)
    if why and st.first("sourced"):  # 查过网的回答：说法要标出处，标的来源里要真有（退回一次）
        return why
    # 只看真从画面、网页读来的字（读到的内容都包在 DATA_OPEN 里）：程序写给你的提示也常说「你的」，那不是画面上的话
    read_in = [x for x in done if planner.DATA_OPEN in x]
    if (copied := borrowed_you(answer, [*(t for _, t in seen), *viewed, *read_in])) and st.first("pov"):
        return (f"回答里的「{copied}」像是照搬了画面上的话。画面上（网页、程序、游戏）写的「你 / Your」是对正在操作的人说的，"
                "也就是你自己：是你做的、你得的，就改成「我」再交；说的本来就是用户自己的东西，就照原样交")
    kept = bool(getattr(rt, "keep_display", False)) and bool(getattr(st.driver, "borrowed", lambda: [])())
    if kept and _HAND_OVER.search(answer) and st.first("handed_over"):  # 借来的窗口留在直播窗里：用户接不了手
        return HANDED_OVER
    counted = [int(m) for x in done for m in _COUNTED.findall(x)]
    stated = {int(m) for x in done for m in _API_TOTAL.findall(x)}  # 网站接口自己说的总数也是读到的
    said = [int(m) for m in _TOTAL.findall(answer) if int(m) not in stated]
    if (counted and said and any(abs(n - max(counted)) > max(3, max(counted) // 5) for n in said)
            and st.first("totaled")):  # 总数要照读到的数：差得多就再核对一次
        return (f"回答里说一共 {'、'.join(map(str, said))}，读全部时一共读到 {max(counted)} 段。"
                "总数要照真读到的数；数不准就别说总数，只说找到的那几条")
    return None
