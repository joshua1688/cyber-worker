"""点了一下之后跟模型说清楚的话：为什么没反应，新出来的东西在哪。"""
from __future__ import annotations

from cyber_worker.automation.agent.common import states_of
from cyber_worker.automation.agent.labels import SELECTED_MARK

GREY = "（它是灰的，现在按不了，再点也一样：换一个不灰的；非它不可就先看前面还有什么没选、没填）"
NEWS_CHARS = 40
BELOW = "（网页变长了，新出来的内容在画面下面，往下滚才看得到）"


WRITING = "（你正在写的框还在写着。加粗、列表这类格式按钮点了画面看不出变化，已经按上了：别再点，接着打字就是新格式）"


def writing(driver) -> bool:
    """正在写富文本、点完焦点还在框里：点的多半是格式按钮，看不出变化不等于没点上。"""
    return bool(getattr(driver, "still_writing", lambda: False)())


def unmoved(label: str, driver=None) -> str:
    """画面没变的原因；说不出是空的。"""
    state = next(iter(states_of([label]).values()), "")
    if state == "勾上了":
        return "（它本来就是勾上的，不用再点）"
    if label.endswith(SELECTED_MARK):
        return "（它本来就是选中的，不用再点：现在显示的就是它的内容）"
    if state == "灰的":
        return GREY
    return WRITING if writing(driver) else ""


def grown(driver) -> str:
    """点完网页往下长了一截，长出来的在画面外。"""
    return BELOW if getattr(driver, "grew_below", lambda: False)() else ""


def quiet_change(driver, rect) -> str:
    """看得见的字没变，其实起作用了：画面外的字变了，或者点的那一处变了样。都没有是空的。
    不说清楚，模型会当成没点上再点一次，把刚选中的又取消。"""
    news: tuple[str, ...] = getattr(driver, "news", tuple)()
    if news:
        return "（起作用了：画面外的字变成了「" + "」「".join(t[:NEWS_CHARS] for t in news) + "」）"
    if rect is not None and getattr(driver, "spot_changed", lambda r: False)(rect):
        return "（字没变，点的这一处变了样：多半是选中了，或者取消了选中。别再点，拿不准就 zoom 看一眼）"
    return ""
