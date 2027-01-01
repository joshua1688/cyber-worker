"""翻过几页由程序数（刷视频、翻图这类一屏一页的）：模型从做过的步骤里自己数，中间夹着看评论就会数错。

只有整页换了才算；在评论、列表里滚不算，往回翻、再翻回来也不算新的。"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from cyber_worker.automation.observation import SCROLL_EDGE
from cyber_worker.engine.planner.checks import squeeze

RETRY, RETRY_GAP = 3, 0.3  # 刚翻完控件可能还没换过来：没看出换页就隔一会儿再读
_CN = {c: i for i, c in enumerate("零一二三四五六七八九十")} | {"两": 2}
_WANTED = re.compile(r"(?:刷|翻|划|滑)(?:过|完|够|满|到)?\s*([0-9]{1,3}|[一二两三四五六七八九十]{1,3})\s*(?:个|条|页|张)")


def wanted_pages(said: str) -> int | None:
    """用户说要翻几个（「往下刷 20 个视频」）；没说是 None。「刷两个再往回刷一个」这种分几段说的不当成总数。"""
    found = _WANTED.findall(said)
    if len(found) != 1:
        return None
    said_n = found[0]
    tens, _, ones = said_n.rpartition("十")
    n = (int(said_n) if said_n.isdigit() else (_CN.get(tens, 1) if tens else 1) * 10 + _CN.get(ones, 0) if "十" in said_n
         else _CN.get(said_n, 0))
    return n if n > 1 else None  # 「刷到一个普通视频为止」说的是刷到哪停，不是刷一个


_ASKED = re.compile(r"(?:刷|翻|划|滑)(?:过|了|完|到)?\s*(?:几|多少)\s*(?:个|条|页|张)")


def counts_pages(said: str) -> bool:
    """用户在意的是翻了几个（「刷 20 个」「一共刷了几个」）；「一共看了多少条评论」问的不是翻页。"""
    return bool(_ASKED.search(said)) or any(n not in ("1", "一") for n in _WANTED.findall(said))


_FLIPS = re.compile(r"刷|翻(?!译)|(?<![计规策])划|滑|[上下]一?[个条张页]")
LEFT = ("（原来那个已经不在屏上了。不是想换一个的话，{tool} 写 {back} 回去；"
        "它的评论、简介、作者要点它旁边的按钮（评论图标、评论数）看，划只会换成别的）")
LEFT_AGAIN = "（这是第 {n} 次从同一个内容划走：在它上面再划还是这样，回去以后改成点按钮）"


def swiped_away(count: PageCount, page: Any, same: Callable[[Any, Any], bool], said: str, tool: str, back: str) -> str:
    """用户没说要一个个翻，却把正在看的那个划走了：提醒怎么回去、该怎么看它的评论。"""
    if _FLIPS.search(said):
        return ""
    n = 1 + sum(same(page, p) for p in count.left)
    count.left.append(page)
    return LEFT.format(tool=tool, back=back) + (LEFT_AGAIN.format(n=n) if n > 1 else "")


_IN_PASSING = re.compile(r"(?:中间|途中|期间|过程中|路上)[^。；]{0,12}(?:挑|选|找|看|点开|收藏|记)"
                         r"|边(?:刷|翻|划|看)边|(?:遇到|碰到|看到)[^。；]{0,12}就")
IN_PASSING = ("（用户要的是翻的时候顺手做：这一个差不多够条件、还没做够数，下一步就在这一个上做，做完再往下翻。"
              "不要记成候选，不用和后面的比哪个更合适，翻完再回头要多翻一倍）")


def in_passing(said: str) -> str:
    """用户要边翻边做（「刷 20 个，中间挑 4 个看评论」）：每翻到一个新的提醒一句；不是就空。"""
    return IN_PASSING if wanted_pages(said) and _IN_PASSING.search(said) else ""


@dataclass
class PageCount:
    """这件事里翻过的页。一个应用、一个方向（上下、左右）各记各的：现在在第几页，两头各翻到过哪。"""
    at: dict[tuple[str, bool], list[int]] = field(default_factory=dict)  # [现在, 最后头, 最前头]，开始时屏上那页是 0
    left: list[Any] = field(default_factory=list)  # 没说要翻却划走了的那几页（见 swiped_away）

    def turn(self, key: tuple[str, bool], forward: bool) -> bool:
        """翻了一页；返回是不是没看过的。"""
        spot = self.at.setdefault(key, [0, 0, 0])
        spot[0] += 1 if forward else -1
        new = spot[0] > spot[1] or spot[0] < spot[2]
        spot[1], spot[2] = max(spot[1], spot[0]), min(spot[2], spot[0])
        return new

    def seen(self, key: tuple[str, bool]) -> int:
        _, last, first = self.at.get(key, (0, 0, 0))
        return last - first

    def where(self, key: tuple[str, bool]) -> str:
        """现在停在哪一页：要回到看过的某一个时，照它知道该往哪边翻、还差几个。"""
        now = self.at.get(key, (0, 0, 0))[0]
        return f"现在在第 {now} 个" if now > 0 else "现在在开始时屏上那个" if now == 0 else f"现在在开始时那个往前第 {-now} 个"

    @property
    def most(self) -> int:
        """卡片上写的数：翻得最多的那一处。"""
        return max((self.seen(k) for k in self.at), default=0)


_OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


def watch(driver: Any, tool: str, args: dict, sleep: Callable[[float], None] = time.sleep,
          said: str = "") -> Callable[[PageCount], str] | None:
    """划之前叫一次：记下停在哪页。返回的函数划完叫，换了页就计数，给出写进「已做」的一句（没换页是空的）。
    划的不是一屏一页的内容、电脑窗口、一下滚到头，都是 None。said 是用户的话：没说要翻就提醒别划走了。"""
    look = getattr(driver, "page_shown", None)
    if look is None or tool not in ("scroll", "swipe") or args.get("edge") or args.get("to") is not None:
        return None
    way = str(args.get("direction", ""))
    before = look(way)
    if before is None:
        return None
    # scroll 的方向是看哪边的内容，swipe 的方向是手指往哪走，正好相反
    ons = ("down", "right") if tool == "scroll" else ("up", "left")
    forward = way in ons
    on = ons[0] if before.vertical else ons[1]
    back = _OPPOSITE[on]

    def after(count: PageCount) -> str:
        for i in range(RETRY):
            now = look(way)
            if now is not None and driver.page_turned(before, now):
                break
            if i + 1 < RETRY:
                sleep(RETRY_GAP)
        else:
            return ""
        key = (before.package, before.vertical)
        new = count.turn(key, forward)
        n = count.seen(key)
        if new and said:
            return (f"（程序数的：这是翻到的第 {n} 个，开始时屏上那个不算）"
                    + swiped_away(count, before, lambda a, b: not driver.page_turned(a, b), said, tool, _OPPOSITE[way]))
        return (f"（程序数的：这是翻到的第 {n} 个，开始时屏上那个不算）" if new
                else f"（程序数的：{count.where(key)}，看过的；翻到过的还是一共 {n} 个。"
                      f"往编号小的翻 {tool} 写 {back}，往编号大的写 {on}）")

    return after


def scroll_target(seen: dict[str, str], target: str) -> str | None:
    """要滚的是哪一项：写的是编号、整句，或者只有一项里有的几个字。对不上、有好几项都有就是 None。"""
    if hit := next((r for r, t in seen.items() if target in (r, t)), None):
        return hit
    want = squeeze(target)
    hits = [r for r, t in seen.items() if want and want in squeeze(t)]
    return hits[0] if len(hits) == 1 else None


SLIVER = 0.15  # 翻一屏以后剩下的不到这一屏的这么多：顺手滚完


def turn(driver: Any, direction: str, amount: int, target: str | None) -> None:
    """滚一屏。只差一条边就到头的滚到头：不然会停在 99%，页面还有没有新内容要加载也看不出来。"""
    where = getattr(driver, "scroll_fraction", None) if direction in ("up", "down") else None

    def at() -> float | None:
        with suppress(Exception):  # 读不出位置不影响滚
            return where(direction, target) if where else None
        return None

    before = at()
    driver.scroll(direction, amount, target)
    after = at() if before is not None else None
    if before is None or after is None:
        return
    left = 1 - after if direction == "down" else after
    if SCROLL_EDGE < left < abs(after - before) * SLIVER:
        moved = getattr(driver, "scroll_moved", None)
        driver.scroll(direction, amount, target)
        if moved is not None:
            driver.scroll_moved = moved
