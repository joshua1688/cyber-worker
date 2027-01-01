"""划了几屏、没划到头就下结论（unsupported claim over a partial view）：「最早一班 17:24」「12 点到 17 点没有车」，
没看的那几屏里就有。用读长内容的工具读的另有 finish.read_short 管，这里只管自己一下下滚着看的。"""
from __future__ import annotations

import re

from cyber_worker.automation.agent.tools.read import END_MARK
from cyber_worker.engine.ranking import SETTLED

_SCROLLED = "滚动 "  # 「滚动 down」；「滚动读全部」是读长内容的结果
# 换了画面，或者另外读过：前面滚的那几下不算了
_MOVED_ON = ("点击 ", "按看到的点", "打开", "借用", "后退", "前进", "刷新", "看网页", "搜索「", "按范围读", "截长图读", "读列表",
             "滚动读", "抽取", "输入 ")
MIDWAY = "这个应用停在上次划到的中段，程序先回到了最上面：从这里往下看"  # 往下划换成回顶时写的
FROM_TOP = "这个列表看不出停在哪，程序先回到了最上面：从这里往下看"  # 不报位置的
UNKNOWN = "滚动位置：看不出来"  # 触屏上的画面不报位置
_ON_SCREEN = ("点击 ", "按看到的点", "打开", "重新打开", "借用", "后退", "前进", "刷新", "换到", "输入 ", "按 ",
              _SCROLLED, "手指", "按范围读", "截长图读", "滚动读", "抽取", "读列表", "读画面", "找「")
_OPENED = ("打开「", "重新打开「", "借用 ")
_READ = ("按范围读", "截长图读", "读列表", "滚动读")
_WENT_ON = re.compile(r"接着划了 (\d+) 屏")  # 程序接着划的那几屏（keep_scrolling）
LEFT_SCREENS = 4  # 离开了的列表：至少划过这么多屏才提，随手划两下找入口的不算
_AT_END = (END_MARK, "已经到底", "在最上面")
# 要看完全部才说得出口的：谁最怎么样、一共多少、哪一段没有
_CLAIM = re.compile(r"最(?:早|晚|低|高|便宜|贵|快|慢|大|小|多|少|长|短|近的|热门|划算)|一共|总共|合计|排名"
                    r"|只有(?:这|那)?[一二两三四五六七八九十\d]+\s*[部个条家趟款种篇]"
                    r"|没有(?:更|别的|其他|其它|再)|(?:之间|之前|以前|之后|以后|其他时段|其余)(?:都|就|也)?(?:没有|没)(?!看|读|划|翻|滚)")


_READ_DOWN = ("滚动读", "截长图读")  # 从现在这屏往下读到底


def unseen_above(done: list[str]) -> str:
    """最近一次是从中间往下读的（读之前往上滚过、没滚到顶）：上面还有没看的。没有这回事是空的。"""
    at = next((i for i in range(len(done) - 1, -1, -1) if done[i].startswith(_READ_DOWN)), -1)
    if at < 0:
        return ""
    before = done[:at]
    while before and before[-1].startswith(("提醒", "记下", "内容没读全")):
        before.pop()
    if before and before[-1].startswith(f"{_SCROLLED}up") and not any(x in before[-1] for x in (*_AT_END, "失败")):
        return "是从中间往下读的，上面还有没看"
    return ""


def started_midway(done: list[str], note: str, request: str = "") -> bool:
    """这一下往下划之前，这个应用打开以后还没划过，而它停在上次划到的中段（note：画面自己报的滚动位置）。
    request：触屏上才给，用户的话。有的列表不报位置：要从里面比出最怎么样的，也当可能在中段。"""
    if not ("上面还有" in note or "上面和下面都还有" in note or (not note and claims_beyond(request))):
        return False
    for line in reversed(done):
        if line.startswith((_SCROLLED, *_READ)):
            return False
        if line.startswith(_OPENED):
            return True
    return not any(line.startswith(_MOVED_ON) for line in done)  # 上一件事留着的窗口：这次没有「打开」那一步


def skimmed(done: list[str]) -> str:
    """现在这个画面只滚着看了几屏、没看到头：返回给用户看的原因；没有这回事是空的。"""
    now = _screens(done)[0]
    return f"只划着看了 {now} 屏，没划到头" if now else ""


def not_scrolled(done: list[str], note: str) -> str:
    """现在这个画面一屏都没往下看，而它自己报着下面还有（note：画面报的滚动位置）：返回原因，没有这回事是空的。
    刚打开、刚点进来、刚跳回最上面就下结论的，数划了几屏是数不出来的。"""
    if "下面还有" not in note and "下面都还有" not in note and note != UNKNOWN:
        return ""
    since: list[str] = []
    if not any(line.startswith(_ON_SCREEN) for line in done):  # 只在后台搜、读网页：屏幕上是什么和这件事无关
        return ""
    for i, line in reversed(list(enumerate(done))):
        if line.startswith(_MOVED_ON):
            # 刚读到底过、又滚回来的，或者程序看出不用再读的；不报位置的，读过一段就由 finish.read_short 管读没读全
            if line.startswith(_READ) and (note == UNKNOWN or any(x in line for x in (*_AT_END, SETTLED))):
                return ""
            if any(x.startswith((_SCROLLED, *_READ)) for x in done[:i]):  # 前面翻过列表，现在停在里面的一条：说的是那个列表
                return ""
            break
        since.append(line)
    seen_end = any(x in line for line in since if line.startswith(f"{_SCROLLED}down") for x in _AT_END)
    if note == UNKNOWN:  # 不报位置的：划过就按划了几屏算（skimmed），一下没划才在这里拦
        return "" if any(x.startswith(_SCROLLED) for x in since) else "只看了打开时的这一屏，没往上往下看过"
    return "" if seen_end else "这一页下面还有没看的内容"


def left_unfinished(done: list[str]) -> str:
    """前面有个列表划了好几屏、没到头就离开了（点进其中几条看详情），后来也没再看完：返回原因。"""
    now, left = _screens(done)
    return f"列表只划着看了 {left} 屏，没划到头" if not now and left >= LEFT_SCREENS else ""


def _screens(done: list[str]) -> tuple[int, int]:
    """没看到头的：（现在这个画面看了几屏，离开了的列表里最长的看了几屏）。
    一屏屏往下划到底才算看全：看了几屏又回到顶上、一下跳到底（中间没看），都不算。"""
    now, left, downs, whole = 0, 0, False, False
    read = False  # 这个应用里的列表已经整个读过：之后回去找其中几条，划的那几下不算没看完
    for line in done:
        if line.startswith(_SCROLLED) and "失败" not in line:
            down, jump = line.startswith(f"{_SCROLLED}down"), "到尽头" in line.split("（")[0]
            if any(x in line for x in _AT_END) and not jump and (down or not downs):
                now, left, whole = 0, 0, True
            elif jump:  # 路上没看：回顶不多算；一下到底算看了头尾两屏
                now = max(now, 2) if down else now if downs else 0
            elif not whole:
                more = _WENT_ON.search(line)
                now += (0 if now else 1) + 1 + (int(more.group(1)) if more else 0)
            downs |= down
        elif line.startswith(_MOVED_ON):
            now, left, downs, whole = 0, left if read else max(left, now), False, False
            if line.startswith(_READ) and any(x in line for x in (*_AT_END, SETTLED)):
                left, read = 0, True
            elif line.startswith(_OPENED):
                read = False
    return now, left


def claims_beyond(answer: str) -> bool:
    """回答里有没有要看完全部才能下的结论。"""
    return bool(_CLAIM.search(answer))
