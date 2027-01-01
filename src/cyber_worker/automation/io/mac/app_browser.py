"""浏览器的标签页、下拉框"""

from __future__ import annotations

import re
import time

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.ax import (
    AX_BUSY,
    Budget,
    text_of,
    walk,
)
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.locator.text import normalize

DROPDOWN_WAIT = 1.5  # 点开下拉框后最多等这么久选项出来


TAB_CLOSE = re.compile(r"\s*(?:关闭标签页|关闭此标签页|关闭|Close Tab|Close)\s*$", re.I)  # 并进标签页名字里的关闭按钮


class BrowserMixin:
    """MacApp 的一部分（mixin）：浏览器的标签页、下拉框"""

    def _tab_buttons(self) -> list:
        """窗口里的标签页（浏览器、设置窗口的分页都是 AXTabGroup 里的一排）。
        不进网页内容里找：长网页有几千个控件，先读它们，读到上限还轮不到浏览器顶上的那排标签页。"""
        if self._win is None:
            return []
        groups, stack, budget = [], [self._win], Budget()
        while stack and budget.take():
            element = stack.pop()
            role = ax.attr(element, "AXRole")
            if role == "AXTabGroup":
                groups.append(element)
                continue
            if role == "AXWebArea" and str(ax.attr(element, "AXURL") or "").startswith(("http://", "https://")):
                continue
            stack.extend(reversed(ax.children(element, role)))
        return [t for g in groups for t in ax.attr(g, "AXChildren") or []
                if ax.attr(t, "AXRole") in ("AXRadioButton", "AXTab")]

    @staticmethod
    def _tab_title(tab) -> str:
        """标签页的名字：不带里面「关闭标签页」这类小按钮的字（有的浏览器把它并进标签页的名字里）。"""
        own = ax.attr(tab, "AXTitle") or ax.attr(tab, "AXDescription")
        if not (isinstance(own, str) and own.strip()):
            parts = [text_of(c) for c in ax.attr(tab, "AXChildren") or [] if ax.attr(c, "AXRole") != "AXButton"]
            own = " ".join(x for x in parts if x)
        return TAB_CLOSE.sub("", str(own)).strip()

    def list_tabs(self) -> list[tuple[str, bool]]:
        """有哪些标签页：（名字, 是不是正在看的）。"""
        return [(self._tab_title(t), ax.attr(t, "AXValue") in (1, True)) for t in self._tab_buttons()]

    def _tab(self, which: str):
        """按名字（包含就算）或第几个（从 1 数）找标签页；对不上或对上几个都报错，不猜。"""
        tabs = self._tab_buttons()
        if not tabs:
            raise LiveError("这个窗口没有标签页")
        which = which.strip()
        if which.isdigit():
            n = int(which)
            if not 1 <= n <= len(tabs):
                raise LiveError(f"只有 {len(tabs)} 个标签页")
            return tabs[n - 1]
        same = [t for t in tabs if normalize(self._tab_title(t)) == normalize(which)]  # 一字不差的优先
        hits = same or [t for t in tabs if normalize(which) in normalize(self._tab_title(t))]
        if len(hits) != 1:
            raise LiveError(f"没有叫「{which}」的标签页" if not hits else f"有 {len(hits)} 个标签页都对得上「{which}」，写第几个")
        return hits[0]

    def switch_tab(self, which: str) -> None:
        if ax.AX.AXUIElementPerformAction(self._tab(which), "AXPress") not in (0, AX_BUSY):
            raise LiveError("这个标签页切不过去")
        self._input, self._seen = None, {}

    def close_tab(self, which: str = "") -> None:
        """关掉一个标签页（不写就是正在看的）：按它自己的关闭按钮，和人一样。
        不用 cmd+w：发给后台程序的 cmd+w 会被当成「关窗口」，整个窗口都没了（实测）。"""
        tabs = self._tab_buttons()
        tab = self._tab(which) if which.strip() else next((t for t in tabs if ax.attr(t, "AXValue") in (1, True)), None)
        if tab is None:
            raise LiveError("这个窗口没有标签页")
        close = self._close_button(tab)
        if close is None or ax.AX.AXUIElementPerformAction(close, "AXPress") not in (0, AX_BUSY):
            raise LiveError("这个标签页找不到关闭按钮")
        self._input, self._seen = None, {}

    @staticmethod
    def _close_button(tab):
        """标签页的关闭按钮：在它里面（Safari），或紧挨在它后面（助手自己的浏览器）。"""
        def closes(e) -> bool:
            name = f"{ax.attr(e, 'AXTitle') or ''}{ax.attr(e, 'AXDescription') or ''}"
            return ax.attr(e, "AXRole") == "AXButton" and bool(TAB_CLOSE.search(name) or "×" in name)
        inside = next((c for c in ax.attr(tab, "AXChildren") or [] if closes(c)), None)
        if inside is not None:
            return inside
        row = ax.attr(ax.attr(tab, "AXParent"), "AXChildren") or []
        at = next((i for i, e in enumerate(row) if e == tab), None)
        after = row[at + 1] if at is not None and at + 1 < len(row) else None
        return after if after is not None and closes(after) else None

    def _menu_items(self) -> list:
        app = ax.AX.AXUIElementCreateApplication(self._pid)
        menus = walk(app, lambda e: ax.attr(e, "AXRole") == "AXMenu")
        return [i for mm in menus for i in ax.attr(mm, "AXChildren") or [] if ax.attr(i, "AXRole") == "AXMenuItem"
                and isinstance(ax.attr(i, "AXTitle"), str) and ax.attr(i, "AXTitle").strip()]

    def _open_dropdown(self, ref: str) -> list:
        element = self._element(ref)
        if ax.attr(element, "AXRole") not in ("AXPopUpButton", "AXComboBox", "AXMenuButton"):
            raise LiveError("这不是下拉框")
        self.reveal(ref)
        if self._menu_items():  # 上一个还开着：不收起来，读到的是它的选项
            self._post_key("Escape")
            closed = time.monotonic() + DROPDOWN_WAIT
            while self._menu_items() and time.monotonic() < closed:
                time.sleep(0.05)
        if ax.AX.AXUIElementPerformAction(element, "AXPress") not in (0, AX_BUSY):
            raise LiveError("下拉框点不开")
        deadline = time.monotonic() + DROPDOWN_WAIT
        while time.monotonic() < deadline:
            items = self._menu_items()
            if items:
                return items
            time.sleep(0.05)
        raise LiveError("下拉框点了没展开选项")

    def dropdown_options(self, ref: str) -> list[str]:
        """下拉框里有哪些选项：展开读完再收起来，什么也不选。"""
        items = self._open_dropdown(ref)
        names = [ax.attr(i, "AXTitle").strip() for i in items]
        self._post_key("Escape")
        return names

    def select_option(self, ref: str, option: str) -> str:
        """下拉框按名字选一项（一字不差优先，其次包含；对上几个就不选）。返回选中的那项。"""
        items = self._open_dropdown(ref)
        names = [ax.attr(i, "AXTitle").strip() for i in items]
        def plain(text: str) -> str:  # 「07」和「7」是同一项
            return re.sub(r"(?<!\d)0+(?=\d)", "", normalize(text))

        same = [i for i, n in zip(items, names, strict=True) if plain(n) == plain(option)]
        near = same or [i for i, n in zip(items, names, strict=True) if normalize(option) in normalize(n)]
        if len(near) != 1:
            self._post_key("Escape")
            listed = "、".join(names[:20])
            raise LiveError(f"选项里没有「{option}」（有：{listed}）" if not near else f"有几项都对得上「{option}」（{listed}）")
        if ax.AX.AXUIElementPerformAction(near[0], "AXPress") not in (0, AX_BUSY):
            self._post_key("Escape")
            raise LiveError("这一项选不上")
        return ax.attr(near[0], "AXTitle").strip()
