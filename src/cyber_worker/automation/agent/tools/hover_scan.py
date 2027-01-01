"""看图表上弹出来的数（hover 写 look）：柱状图、折线图、日历热力图。
画布上的柱子、点没有编号，数值又要停上去才弹出来，程序从左到右（不行再从上到下）扫一遍，把每一处弹出来的字收齐。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

from cyber_worker.automation.agent.base import Driver, LiveError, Rect
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.tools.look import label_of
from cyber_worker.engine.planner.prompt import DATA_CLOSE, DATA_OPEN

STOPS = 60       # 扫一趟停多少处：再密的图（一个月每天一格）也能每格停到
PEEKS = 6        # 先稀稀地试几处，看横着还是竖着扫
LEVELS = (0.84, 0.6)  # 横着扫时停在图的多高，依次试（矮柱子只有靠下才碰得到）；竖着扫时是离右边多远
REST = 0.06      # 每处停多久再读
SCAN_MAX = 40.0  # 一共最多扫多少秒
SHOWN = 80       # 最多交回多少处


def collect(box: Rect, down: bool, levels: Sequence[float], stops: int, go: Callable[[float, float], None],
            read: Callable[[], list[str]], plain: set[str], stopped: Callable[[], bool]) -> list[str]:
    """横着（down=False）或竖着一处处停过去，记下每处比平时多出来的字，一样的只记一次。
    这一处没弹字就换个高低再试：柱子有高有矮。"""
    x, y, w, h = box
    out: list[str] = []
    for i in range(stops):
        far = (i + 0.5) / stops
        for level in levels:
            if stopped():
                return out
            go(*((x + w * (1 - level), y + h * far) if down else (x + w * far, y + h * level)))
            if new := " ".join(t for t in read() if t not in plain):
                if new not in out:
                    out.append(new)
                break
    return out


def scan(box: Rect, go, read, plain: set[str], stopped) -> list[str]:
    """先稀稀地试，横着、竖着哪边弹出来的字多，就照那边细扫。"""
    tried = {down: len(collect(box, down, LEVELS, PEEKS, go, read, plain, stopped)) for down in (False, True)}
    if not max(tried.values()):
        return []
    return collect(box, tried[True] > tried[False], LEVELS, STOPS, go, read, plain, stopped)


def _scan_picture(rt, c: Turn, look: str) -> str:
    driver: Driver = c.driver
    go = getattr(driver, "hover_at", None)
    if go is None or rt.locate is None:
        return f"在「{look}」上停一遍失败：这里停不了鼠标"
    step = rt._begin(c.run, f"看「{label_of(look)}」上每一处的数", c.d.think)
    import cv2
    try:
        geo, img = driver.geometry(), driver.capture()
        at = rt.locate(cv2.imencode(".png", img)[1].tobytes(), f"{look}（整张图，连横轴一起框进去）")
        if at is None:
            raise LiveError("画面上没找到它，换个说法（标题、在哪）再试")
        box = (geo.x + at[0] * geo.width, geo.y + at[1] * geo.height, (at[2] - at[0]) * geo.width, (at[3] - at[1]) * geo.height)
        driver.scanning = True  # type: ignore[attr-defined]
        go(box[0] + box[2] / 2, box[1] - 4)  # 先停在图外面：这时有的字都不是弹出来的
        rt._sleep(REST)
        plain = {t for _, t in driver.elements()}

        def rest(x: float, y: float) -> None:
            rt._check()
            go(x, y)
            rt._sleep(REST)

        end = time.monotonic() + SCAN_MAX
        got = scan(box, rest, lambda: [t for _, t in driver.elements()], plain, lambda: time.monotonic() > end)
    except (LiveError, OSError, ValueError, TypeError) as e:
        step.failed, step.think = True, str(e)
        return f"在「{look}」上停一遍失败：{e}"
    finally:
        driver.scanning = False  # type: ignore[attr-defined]
    if not got:
        return f"在「{look}」上从头到尾停了一遍，没有弹出字：数可能直接写在图上，用 zoom 看"
    more = f"（还有 {len(got) - SHOWN} 处没列）" if len(got) > SHOWN else ""
    shown = "\n".join(got[:SHOWN])
    return f"在「{look}」上停了一遍，{len(got)} 处弹出了字，按扫过的顺序：{DATA_OPEN}\n{shown}\n{DATA_CLOSE}{more}"


@tool("hover_look", window=True)
def _do_hover_look(rt, c: Turn) -> None:
    c.done.append(_scan_picture(rt, c, str(c.args["look"]).strip()))
