"""读着长内容，页面被换掉了：点「展开回复」跳去登录、划着划着弹出整页的登录。那一页也划不动，不能当成读到底了。"""
from __future__ import annotations

from collections.abc import Callable

NO_FOLDS = "点展开会跳到别的页面（多半要登录），已经退回来接着读；没点开的回复没读到"
LEFT = "读到一半跳到了别的页面（多半要登录），后面的没读到"


def replaced(before: dict, now: dict) -> bool:
    """两屏一个相同的字都没有：不是同一页了。滚动时两屏总有重叠，标题栏、底部的栏也还在。"""
    was, new = ({t.strip() for t in s.values() if len(t.strip()) > 1 and not t.startswith("图标")} for s in (before, now))
    return bool(was and new) and not was & new


def come_back(driver, before: dict, settle: Callable[[dict], dict]) -> dict | None:
    """触屏按一下返回，退回原来那一页就给那一屏；退不回去、不是触屏是 None。"""
    if not getattr(driver, "touch", lambda: False)():
        return None
    driver.press_key("back")
    now = settle({})
    return None if replaced(before, now) else now
