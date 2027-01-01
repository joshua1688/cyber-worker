"""读控件：给模型看的控件、找字、字在屏幕上的位置、网页正文和链接"""

from __future__ import annotations

import re
import time
import urllib.parse
from contextlib import suppress

import cv2
import numpy as np

from cyber_worker.automation.agent.labels import DROPDOWN
from cyber_worker.automation.io.mac import ax, console, file_panel, page_upload, toggle_labels, value_fields
from cyber_worker.automation.io.mac.app_device_tree import matcher
from cyber_worker.automation.io.mac.ax import (
    Budget,
    Spot,
    apart,
    line_rects,
    read_tree,
    rect_within,
    text_of,
    toggle_mark,
    walk,
)
from cyber_worker.automation.io.mac.feed_groups import feed_groups, web_area
from cyber_worker.automation.io.mac.scrolling import (
    area_name,
    in_view,
    scroll_place,
    scroller_of,
)
from cyber_worker.automation.io.mac.spot_marks import mark_highlighted, mark_up
from cyber_worker.automation.io.mac.web import (
    OWN_BROWSER,
    QUOTE_PIECE,
    SAFARI,
    collapse_spaces,
    downloadable,
    host_of,
    quote_span,
    skeleton,
    tell_browser,
)
from cyber_worker.automation.live import BLIND_CHARS, LiveError, Rect
from cyber_worker.automation.locator.text import normalize
from cyber_worker.automation.vision.change import where_in

SPOTS_MAX = 60  # 一个画面最多列这么多个认出来的东西


SPOT_MIN = 6.0  # 小于这么多点的框不要（检测模型偶尔给出的碎点）


MIN_CHAR_W = 3  # 量出来的几行加起来，平均每个字至少这么宽（点），不然当量错了


TEXT_CACHE = 30.0  # 画面标注找字时，整个窗口的字记多久（秒）


INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}


UNNAMED_IMAGE = "[图片，没写名字：要知道是什么得放大看]"  # 句子里夹的图没有替代文字
SENTENCE_CHARS = 3    # 一行里至少这么多个字（字母、数字、汉字）才算一句话
LINE_TALL = 2.5       # 一行字的那一块：不比这个小图高这么多倍
IMAGE_URLS = ("http://", "https://", "data:image/")
IMAGE_KIDS = 40        # 链接 / 格子里往下最多看这么多个元素找图
IMAGE_OVERLAP = 0.6    # 按框找图：交并比到这么多才算同一张


def overlap(a: Rect, b: Rect) -> float:
    """两个框（x, y, 宽, 高）的交并比（IoU）。"""
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


ADDRESS_LABEL = "地址和搜索"  # 自己的浏览器地址栏的 aria-label（browser/chrome.html）


TAB_ROLES = ("AXRadioButton", "AXTab")  # 标签页在系统里的角色


TAB_TITLE_CHARS = 30  # 「当前画面」里每个标签页的名字最多带几个字


FIND_NODES = 20000  # find 读整个窗口最多看多少个控件（实测 1180 集的网页 3656 个，0.13 秒）


FIND_NEST = 3  # 嵌在已找到的控件里几层以内、字又一样的，算同一处


# find 的 role：照 ARIA / Playwright getByRole 的叫法
FIND_ROLES = {"link": {"AXLink"}, "button": {"AXButton", "AXPopUpButton", "AXMenuButton"}, "textbox": INPUTS,
              "checkbox": {"AXCheckBox"}, "radio": {"AXRadioButton"}, "menuitem": {"AXMenuItem"}, "text": {"AXStaticText"}}


SCROLL_AREAS = 3  # 画面描述里最多说几块滚动区域滚到了哪


SCROLL_SHARE = 0.1  # 占窗口面积这么多以上的滚动区域才说（小下拉框、输入框里的不说）


WINDOW_BUTTONS = ("AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton")


CHROME_PAD = 4  # 窗口按钮四周多让开几点


CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")


def junk_label(text: str) -> bool:
    """认出来的字是不是图标认错的：没有汉字、不超过两个字符（「0」「三」以外的单个汉字也算：一个字多半是图标）。"""
    t = text.strip()
    return not t or (len(t) <= 2 and not CJK_CHAR.search(t)) or len(t) == 1


SELECT_DIFF = 40  # 这一行四周的底色和同一列别的行差这么多（RGB 距离）：是高亮选中的那行
SELECT_PAD = 6  # 量底色时往字框外多看几点


def _ground(shot: np.ndarray, rect: Rect, origin: tuple[float, float], k: float) -> np.ndarray | None:
    """一个框四周（往外 SELECT_PAD 点那一圈）的底色：中位数。"""
    x0, y0 = int((rect[0] - origin[0] - SELECT_PAD) * k), int((rect[1] - origin[1] - SELECT_PAD) * k)
    x1, y1 = int((rect[0] - origin[0] + rect[2] + SELECT_PAD) * k), int((rect[1] - origin[1] + rect[3] + SELECT_PAD) * k)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(shot.shape[1], x1), min(shot.shape[0], y1)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    patch = shot[y0:y1, x0:x1, :3].reshape(-1, 3)
    edge = np.concatenate([shot[y0, x0:x1, :3], shot[y1 - 1, x0:x1, :3], shot[y0:y1, x0, :3], shot[y0:y1, x1 - 1, :3]])
    return np.median(edge if len(edge) else patch, axis=0).astype(float)


def selected(items: list[tuple[Spot, str]], shot: np.ndarray, origin: tuple[float, float], k: float) -> list[tuple[Spot, str]]:
    """一列里有好几行字（菜单、侧边列表），只有一行的底色和别的都不一样（高亮）：那行是选中的，名字后面标「（选中）」。"""
    rows = [i for i, (sp, name) in enumerate(items) if not name.startswith("图标")]
    out = list(items)
    for i in rows:
        a = items[i][0].rect
        col = [j for j in rows if (b := items[j][0].rect)[0] < a[0] + a[2] and a[0] < b[0] + b[2]]  # 左右有重叠：同一列
        if len(col) < 3 or min(col) != i:
            continue
        grounds = {j: g for j in col if (g := _ground(shot, items[j][0].rect, origin, k)) is not None}
        if len(grounds) < 3:
            continue
        usual = np.median(np.array(list(grounds.values())), axis=0)
        odd = [j for j, g in grounds.items() if float(np.linalg.norm(g - usual)) > SELECT_DIFF]
        if len(odd) == 1:
            j = odd[0]
            out[j] = (items[j][0], f"{items[j][1]}（选中）")
    return out


MAX_ELEMENTS = 80  # 只给模型看这么多，够用又省


LABEL_CHARS = 60  # 按钮每项给模型多少字


TEXT_CHARS = 400  # 一段文字给多少：评论、棋盘这类一大段，截在 60 字就看不到后半截（贪吃蛇的果子在后几行）


FIELD_NAME = 24  # 输入框的名字最多写几个字
INPUT_CHARS = 1500  # 输入框、大块文字
READ_CHARS = 40000  # 读长内容时一段字最多给多少：日志、命令输出常常整页就是一段；再长的写明没显示完


PICK_ONLY = "不能打字，点开了选"


def field_name(element, role: str, shown: str, caption: str = "") -> str:
    """网页输入框叫什么：填了字以后提示就看不见了，写上才分得清哪个是标题、哪个是正文。
    没名字的用它旁边的字（caption），再说是不是多行（正文框常常不写名字）、是不是空的。"""
    name = next((v for k in ("AXTitle", "AXDescription", "AXPlaceholderValue")
                 if isinstance(v := ax.attr(element, k), str) and v.strip()), "") or caption
    name = " ".join(name.split()).replace("：", " ")[:FIELD_NAME]
    parts = [name] if name and name != shown else []
    if role == "AXTextArea":
        parts.append("多行")
    if role in value_fields.ROLES:
        parts.append(value_fields.format_note(element, role))
    if role in INPUTS and not ax.grey_mark(element, role) and console.fixed(element):  # 日期框常这样：往里打字没用，要点开了选
        parts.append(PICK_ONLY)
    if not shown:
        parts.append("空的")
        hint = ax.attr(element, "AXPlaceholderValue")  # 框里的灰字常写着格式：先看到就不会填错了再改
        if isinstance(hint, str) and (hint := " ".join(hint.split())[:FIELD_NAME]) and hint != name:
            parts.append(f"提示写着「{hint}」")
    return f"（{'，'.join(parts)}）" if parts else ""


class ReadMixin:
    """MacApp 的一部分（mixin）：读控件：给模型看的控件、找字、字在屏幕上的位置、网页正文和链接"""

    def _spots(self, shot: np.ndarray | None = None) -> list[tuple[Spot, str]]:
        """截图上找到的能点的东西 + 框里认出的字（认不出写「图标」），全局坐标（点）。shot：别处截好的整个窗口。"""
        try:
            shot, (x0, y0, w, _h) = self.capture() if shot is None else shot, self._bounds()
        except LiveError:
            return []
        k = shot.shape[1] / w  # 截图像素 / 点
        texts = []
        if self._ocr is not None:
            with suppress(Exception):
                texts = self._ocr(shot)
        out = []
        chrome = self._window_buttons()

        def on_chrome(cx: float, cy: float) -> bool:  # 窗口的关闭、最小化、缩放按钮不当成画面上的东西：点了会把窗口关掉
            return any(r[0] - CHROME_PAD <= cx <= r[0] + r[2] + CHROME_PAD and r[1] - CHROME_PAD <= cy <= r[1] + r[3] + CHROME_PAD
                       for r in chrome)

        boxes = []
        for bx, by, bw, bh, _score in self._detect.detect(shot, scale=k)[:SPOTS_MAX]:
            if bw / k < SPOT_MIN or bh / k < SPOT_MIN or on_chrome(x0 + (bx + bw / 2) / k, y0 + (by + bh / 2) / k):
                continue
            boxes.append((bx, by, bw, bh))
        used: set[int] = set()
        for bx, by, bw, bh in boxes:
            inside = [i for i, t in enumerate(texts) if bx <= t.x + t.w / 2 <= bx + bw and by <= t.y + t.h / 2 <= by + bh]
            used.update(inside)
            label = " ".join(texts[i].text for i in inside).strip()[:LABEL_CHARS]
            label = "" if junk_label(label) else label  # 图标认成的「0」「三」「O=」：当没字的图标，不让模型当成名字
            rect = (x0 + bx / k, y0 + by / k, bw / k, bh / k)
            where = where_in(rect, (x0, y0, w, _h))  # 没有字的只能说在哪：「图标（右上方）」
            out.append((Spot(rect, label or "图标"), label or f"图标（{where}）"))
        boxed = {id(s) for s, _ in out}
        for i, t in enumerate(texts):  # 不在任何框里的字也能点：列表里的一行行入口（「朋友圈」「视频号」）检测框不住
            if i in used or junk_label(t.text.strip()):
                continue
            rect = (x0 + t.x / k, y0 + t.y / k, t.w / k, t.h / k)
            if on_chrome(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2):
                continue
            out.append((Spot(rect, t.text.strip()[:LABEL_CHARS]), t.text.strip()[:LABEL_CHARS]))
        out = selected(apart(out), shot, (x0, y0), k)
        if self.touch():  # 电脑网页的横排什么都有（商品、导航、广告），照底色认不够准
            out = mark_highlighted(out, shot, (x0, y0), k)
        with suppress(cv2.error, ValueError):  # 标不出来就照原样给
            out = mark_up(out, shot, (x0, y0, w, _h), boxed, self.touch(), self._ocr)
        out.sort(key=lambda it: (round(it[0].rect[1] / 20), it[0].rect[0]))  # 按屏幕顺序：从上到下、从左到右
        return out[:SPOTS_MAX * 2]

    def _window_buttons(self) -> list[Rect]:
        """这个程序各个窗口（主窗口和弹出的小窗口）左上角的关闭、最小化、缩放按钮在哪（系统给的）。"""
        wins = list(ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []) if self._pid else []
        if self._win is not None and self._win not in wins:
            wins.append(self._win)
        out = []
        for win in wins:
            for name in WINDOW_BUTTONS:
                button = ax.attr(win, name)
                rect = ax.frame_of(button) if button is not None else None
                if rect is not None:
                    out.append(rect)
        return out

    def _spot_ref(self, spot: Spot) -> str:
        """同一个位置的东西下次还是同一个编号（大致同一块，挪了几点也算）。"""
        key = ("spot", round(spot.rect[0] / 8), round(spot.rect[1] / 8), round(spot.rect[2] / 8), round(spot.rect[3] / 8))
        return self._refs.setdefault(key, f"e{len(self._refs) + 1}")

    def _name_of(self, box: Rect, win: Rect) -> str:
        """这块是什么：先问那个位置的控件叫什么；问不到说方位（「右下方」）。"""
        el = ax.element_at(self._pid, box[0] + box[2] / 2, box[1] + box[3] / 2)
        for _ in range(4):  # 往上找一层有名字的（按钮里的图标没名字，按钮有）
            if el is None:
                break
            label = str(ax.attr(el, "AXTitle") or ax.attr(el, "AXDescription") or "").strip()
            if label and len(label) <= 20:
                return f"「{label}」那块"
            el = ax.attr(el, "AXParent")
        return f"{where_in(box, win)}那块"

    def _web(self) -> bool:
        return self._now.get("bundle") in (OWN_BROWSER, SAFARI)

    def where(self) -> tuple[str, str]:
        """现在用的是哪个程序（bundle id）、哪个网站（host，不是浏览器就空）：保密内容只能填回给它的地方。"""
        bundle = str(self._now.get("bundle") or "")
        if not self._web() or self._win is None:
            return bundle, ""
        if bundle == OWN_BROWSER:  # 自己的浏览器：地址栏里就是当前标签页的网址
            found = walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXTextField"
                          and ax.attr(e, "AXDescription") == ADDRESS_LABEL)
            url = str(ax.attr(found[0], "AXValue") or "") if found else ""
        else:  # Safari 的地址栏常只写域名：读网页区域自己的网址
            found = walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXWebArea"
                          and str(ax.attr(e, "AXURL") or "").startswith(("http://", "https://")))
            url = str(ax.attr(found[0], "AXURL") or "") if found else ""
        return bundle, host_of(url)

    def _read(self, visible: bool = False) -> list[tuple]:
        """读控件树。visible=True 只读画面上看得见的（给模型看的「当前画面」），画面外有什么记在 self._away。"""
        budget = Budget()
        out: list[tuple] = []
        away: dict | None = {} if visible else None
        for window in self._windows():
            read_tree(window, budget, out, away=away)
        self._complete = not budget.cut
        if away is not None:
            self._away = away
        return out

    def _matches(self, element, role: str) -> bool:
        return normalize(self._wanted) in normalize(text_of(element, INPUT_CHARS if role in INPUTS else LABEL_CHARS))

    def elements(self) -> list[tuple[str, str]]:
        """给模型看的控件。放不下时：正在输入的和 find 找到的最优先，然后弹窗里的、能操作的、普通文字；显示时还按屏幕顺序。"""
        if self._win is None or self._gone():  # 没有在用的程序（或刚被关掉）：画面是空的，要用就重新打开
            return []
        marks = [("", time.monotonic())]

        def mark(name: str) -> None:
            marks.append((name, time.monotonic()))
            self.read_parts = {n: round(t - marks[i][1], 1) for i, (n, t) in enumerate(marks[1:])}

        self._keep_on_screen()
        mark("跟窗口")
        if self.touch():  # 投屏的手机 / 平板：控件在设备上，不在这个窗口里
            self._groups, self._hidden, self._away = {}, 0, {}
            return self._device_elements()
        self._new_page()
        self._tall = (self._page_box() or (0, 0, 0, 0.0))[3]
        mark("认网页")
        found = self._read(visible=True)  # 只给看得见的（像浏览器助手只看视口）：长网页滚到哪，看到的就是哪
        listed = {item[0] for item in found}
        found += [hit for hit in self._hits if hit[0] not in listed]  # find 找到的画面外的也列上，点它时会先滚过去
        focused = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")
        mark("读控件")

        def rank(item) -> int:
            element, role, urgent = item[1]
            if element == focused or (self._wanted and self._matches(element, role)):
                return 0
            # 图、字、链接一档（放不下时按屏幕顺序留，正文不输给侧栏的推荐链接），按钮、输入框这些操作控件在前
            return 1 if urgent else 3 if role in ("AXStaticText", "AXImage", "AXLink") else 2

        # 复述所在链接、按钮名字的字只在有名额上限时省掉；边滚边读要全部（认一条条内容时名字就是链接里的那段字）
        # 浏览器顶上的标签页写明是标签页：它的名字常和网页里的字一样，不写明会被当成网页内容
        tabs = self._tab_buttons() if self._web() and any(item[1] in TAB_ROLES for item in found) else []
        rows = [(e, "" if e in tabs else role) for e, role, _ in found]
        twice, named = (set(), {}) if self._reading else toggle_labels.pair(
            rows, ax.TOGGLES, lambda e: text_of(e, LABEL_CHARS), ax.frame_of)
        for at, name in named.items():
            if toggle_labels.CELL in name:
                self._toggle_names[found[at][0]] = name
            named[at] = self._toggle_names.get(found[at][0], name)
        nth = {} if self._reading else toggle_labels.numbered(rows, lambda e: text_of(e, LABEL_CHARS), ax.frame_of)
        ranked = sorted(((at, item) for at, item in enumerate(found)
                         if self._reading or not (at in twice or ax.names_parent(item[0], item[1]))), key=rank)
        chosen: list[tuple[int, object, str, str]] = []
        looked = 0
        for at, (element, role, _urgent) in ranked:
            if len(chosen) >= MAX_ELEMENTS and not self._reading:
                break
            looked += 1
            # 大块文字（比如系统信息的详情）截短了就读不到内容
            text = text_of(element, INPUT_CHARS if role in INPUTS else (READ_CHARS if self._reading else TEXT_CHARS)
                           if role == "AXStaticText" else LABEL_CHARS) or named.get(at, "")
            if role == "AXImage":  # 夹在句子里的图：有名字写名字，没名字写明要看图才知道
                text = f"[图片：{text}]" if text else UNNAMED_IMAGE
            if role == "AXTextArea" and not self._web() and self.is_console(element):  # 命令行：最后一屏，换行照原样
                text = console.screen_of(element)
            if role in value_fields.ROLES:
                text = value_fields.reading(element, role)
                if role == "AXSlider" and self._sliders.setdefault(element, text) != text:
                    continue  # 没人动它自己在走：视频、音乐的进度条，列出来画面就一直在变
            if text or role in INPUTS or role in value_fields.ROLES:
                chosen.append((at, element, role, text))
        self._hidden = len(found) - looked
        mark("取字")
        self._seen = {}
        out = []
        texts: dict[str, str] = {}  # 编号 → 控件自己的字（不带记号）
        web = self._web()
        named_by = {} if self._reading or not web else toggle_labels.captions(
            rows, INPUTS | value_fields.ROLES, lambda e: text_of(e, LABEL_CHARS), ax.frame_of)
        for at, element, role, text in sorted(chosen, key=lambda c: c[0]):
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            if role not in INPUTS and role not in value_fields.ROLES:  # 输入框的字随时会变，不拿来核对
                texts[ref] = text
            if role == "AXTextArea" and self._console_pid == self._pid and console.fixed(element):
                text = f"{console.LABEL}：\n{text}\n"
            elif role in INPUTS or role in value_fields.ROLES:  # 点中输入框界面不会变：写明白，不然模型以为没点上
                named = field_name(element, role, text, named_by.get(at, "")) if web else ""
                text = f"输入框{'（已选中）' if element == self._input else ''}{named}：{text}"
            elif role == "AXPopUpButton":  # 不写明是下拉框，模型会当输入框往里打字
                text = f"{DROPDOWN}{field_name(element, role, text)}：{text}"
            elif role in TAB_ROLES and element in tabs:
                text = f"标签页：{text}"
            fold = ax.fold_mark(element, role) if web else ""
            out.append((ref, f"{text}{nth.get(at, '')}{toggle_mark(element, role)}{fold}{ax.grey_mark(element, role)}"))
        found_tables: list = []
        self._groups = (self._feed_groups() if self._reading and self._web() else None) or ax.group(self._seen, found_tables)
        self._listed.remember(out, self._seen, texts, self._groups)
        # 读信息流时按帖子分组，不往外找表格：还是上次那张
        self._table_found = found_tables or (self._table_found if self._reading else [])
        self._table_rows = self._tables.read(self._table_found) if self._table_found else []
        mark("分组")
        if self._detect is not None and sum(len(t.strip()) for _r, t in out) < BLIND_CHARS:
            # 读不到控件的程序（游戏、画布）：在截图上找能点的东西，同样编号，点它就是点那个位置
            for spot, label in self._spots():
                ref = self._spot_ref(spot)
                self._seen[ref] = spot
                out.append((ref, label))
        return out

    def _feed_groups(self) -> dict[str, int] | None:
        """读长网页时按重复结构认一条条记录（帖子、评论）来分组；认不出返回 None。认出的名字、时间、
        回复谁记进 feed_facts（这次读到的都留着，翻走的也在）。"""
        area = web_area(self._win)
        if area is None:
            return None
        found = feed_groups(area, ax.frame_of(self._win), self._seen)
        if found is None:
            return None
        groups, facts = found
        for f in facts:
            p = f.pop("parent")
            f["parent_text"] = facts[p]["text"] if p is not None and p < len(facts) else ""
        self.feed_facts = [*self.feed_facts, *facts]
        return groups

    def from_picture(self) -> bool:
        """上次给的「当前画面」是不是从截图上认出来的（读不到控件的程序，微信这类）：这种要读长内容就截长图。"""
        if self.touch():  # 设备上的控件也是按位置记的：控件读得到就不算
            return self.pulse() is None
        return any(isinstance(e, Spot) for e in self._seen.values())

    def groups(self) -> dict[str, int]:
        """编号 → 第几组：同一条帖子、同一行里的字和按钮是一组。模型才分得清「评论」按钮是谁那条的。"""
        return dict(self._groups)

    def scroll_note(self) -> str:
        """画面上主要的几块可滚动区域滚到了哪：读系统滚动条的位置（macOS 平时把滚动条藏起来，截图里常看不到，
        这里不看图也读得到）。到没到底由程序说，模型不用猜。读不到滚动条的不说。"""
        if self.touch():
            return self.place_note()
        win = ax.frame_of(self._win) if self._win is not None else None
        areas = [(e, r) for e, r in self._away.get("areas") or [] if win and r[2] * r[3] >= SCROLL_SHARE * win[2] * win[3]]
        if not areas:
            return ""
        areas.sort(key=lambda x: -x[1][2] * x[1][3])
        out = []
        for element, rect in areas[:SCROLL_AREAS]:
            where = scroll_place(element)
            if where is None:
                continue
            if "放得下" in where and (self._away.get("above") or self._away.get("below")):
                # 这一块自己不滚，可里面有内容在画面外（网页里的小滚动框，辅助功能不单独给它滚动条）
                more = "和".join(w for w, k in (("上面", "above"), ("下面", "below")) if self._away.get(k))
                where = f"：外面这层不滚，但里面的内容{more}还有（滚动时对着内容滚，到没到头看画面变不变）"
            ref = "" if self._is_page(element) else next(
                (r for r, e in self._seen.items() if (b := ax.frame_of(e)) is not None and rect_within(b, rect)), "")
            out.append(f"{area_name(element)}{f'（{ref} 所在那块）' if ref else ''}{where}")
        return ("滚动位置：" + "；".join(out)) if out else ""

    def _is_page(self, area) -> bool:
        page = self._page()
        return page is not None and scroller_of(page) == area

    def table_rows(self) -> list[list[str]]:
        """画面上最大的那张表，一行行格子（连画面外的行）；没有是空的。"""
        return self._table_rows

    def screen_note(self) -> str:
        """当前画面没列全时要告诉模型：不说的话，它会以为没有。"""
        notes = [note] if (note := self.focus_note()) else []
        with suppress(Exception):  # 读不到不影响别的
            if self.panel_open():
                notes.append(page_upload.NOTE if self.page_wants_file() else file_panel.PANEL_NOTE)
        if self._now.get("popover"):
            notes.append("这是从窗口里弹出来的小卡片，要回到原来的窗口按 esc 收起它")
        if device := self.device_note():
            notes.append(device)
        elif self.touch() and (page := self.page_note()):
            notes.append(page)
        if self._console_pid == self._pid and self.console() is not None:
            notes.append(console.NOTE)
        if self.loading():
            notes.append("网页还在加载，内容可能还没出全")
        tabs = self.list_tabs() if self._web() else []
        if len(tabs) > 1:  # 开着几个标签页：每一步都说，切换时不用先查（browser-use 每一步也带着）
            notes.append("标签页：" + "；".join(f"{i}. {t[:TAB_TITLE_CHARS]}{'（正在看）' if on else ''}"
                                               for i, (t, on) in enumerate(tabs, 1)))
        if where := self.scroll_note():
            notes.append(where)
        away = [w for w, k in (("上面", "above"), ("下面", "below")) if self._away.get(k)]
        if away:
            notes.append(f"只列了画面上看得见的，画面{'和'.join(away)}还有内容：要看就 scroll（要最前、最后的用 edge 一下到头），"
                         "要找什么用 find（找到的会列出来，点它会先滚过去）")
        if self._hidden:
            notes.append(f"还有约 {self._hidden} 项没列出，要找什么用 find")
        if not self._complete:
            notes.append("这个程序控件太多或没响应，没读完，列出的可能不全")
        return "；".join(notes)

    def find(self, text: str = "", pattern: str = "", role: str = "", exact: bool = False, within: str = "") -> int:
        """找控件，像 Playwright 的定位器：按字（包含就算，exact 一字不差）或正则 pattern，
        可只找某一类（role：link / button / textbox / checkbox / radio / menuitem / text），
        可只在某一块里找（within：那一块的编号，或那一块里的一段字，取它所在的那一块）。
        整个窗口找（画面外的也算），找到的每一处都分配编号，下一次排在当前画面最前面。返回找到几处（去掉重复）。"""
        rule = re.compile(pattern) if pattern else None
        roles = FIND_ROLES.get(role) if role else None
        if role and roles is None:
            raise LiveError(f"role 只能是 {'、'.join(FIND_ROLES)}")
        self._wanted = text if not rule and not exact else ""
        if not (rule or normalize(text) or roles):
            self._hits, self._found = [], []
            return 0
        if self.touch():
            self._hits, self._wanted = [], ""
            self._found = self._device_find(matcher(text, rule, exact))
            return len(self._found)
        roots = [self._block(within)] if within else self._windows()
        budget = Budget()
        budget.nodes = FIND_NODES  # 找东西要读全：长网页几千项，读一遍也只要零点几秒
        items: list[tuple] = []
        for root in roots:
            read_tree(root, budget, items)
        hits, found = [], []
        kept: dict = {}  # 已经算过的控件 → 它的字：嵌在里面、字又一样的（链接里的那段字）不再算一处
        for element, kind, urgent in items:
            if roles is not None and kind not in roles:
                continue
            # 要交回原文（链接、价格行）：按段落的长度读，按钮的 60 字会把链接截断
            shown = text_of(element, INPUT_CHARS if kind in INPUTS else TEXT_CHARS)
            if rule:
                ok = bool(rule.search(shown))
            elif text:
                ok = normalize(shown) == normalize(text) if exact else normalize(text) in normalize(shown)
            else:
                ok = bool(shown.strip())
            if not ok:
                continue
            hits.append((element, kind, urgent))
            key = " ".join(shown.split())
            up, inner = element, False
            for _ in range(FIND_NEST):
                up = ax.attr(up, "AXParent")
                if up is None:
                    break
                if kept.get(up) == key:
                    inner = True
                    break
            if not inner:  # 不同地方同名的（页头和列表里都有「第7集」）照样各算一处
                kept[element] = key
                ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
                self._seen[ref] = element
                found.append((ref, key))
        self._hits, self._found = hits[:MAX_ELEMENTS], found
        if not hits:
            self._wanted = ""
        return len(found)

    def _block(self, within: str):
        """within 指的那一块：编号就是那个控件；一段字就取写着它的控件所在的那一块（往外一层）。"""
        if within in self._seen:
            return self._seen[within]
        for element, _role, _ in self._read():
            if normalize(within) and normalize(within) in normalize(text_of(element)):
                return ax.attr(element, "AXParent") or element
        raise LiveError(f"没找到「{within}」这一块，within 写它的编号或那一块里的一段字")

    def text_bounds(self, quote: str, reveal: bool = False) -> tuple[Rect, str, list[Rect]] | None:
        """一句话在屏幕上的位置（画面标注用）：（外框, "quote", 每一行的范围）是那几行字本身；
        拿不到一段字的范围就是写着它的整块控件（外框, "box", []）。reveal=True 先把它滚进画面。
        同一句出现好几次（回复里引用了原话，「>」开头）时用原话那一份。找不到、不在画面上是 None。"""
        want = collapse_spaces(quote)
        if not want or self._win is None:
            return None
        hits = self._quote_hits(want)
        if hits and not all(quote_span(str(ax.attr(e, "AXValue") or ""), quote) for *_, e, _t in hits):
            hits = self._quote_hits(want, fresh=True)  # 记下的字对不上了（网页变了）：重读
        if not hits:
            return None
        _quoted, _size, element, text = min(hits, key=lambda h: h[:2])  # 原话优先（引用的那份排后面），再挑最贴近的一块
        if reveal:
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            self.reveal(ref)
        rect = ax.frame_of(element)
        if rect is None or not in_view(rect, element):
            return None
        span = quote_span(text, quote)
        lines = line_rects(element, *span) if span else []
        # 量出来比这句话该有的短得多：不画一个小点，整块框出来
        if sum(r[2] for r in lines) < (span[1] if span else len(want)) * MIN_CHAR_W:
            return rect, "box", []
        x0, y0 = min(r[0] for r in lines), min(r[1] for r in lines)
        x1, y1 = max(r[0] + r[2] for r in lines), max(r[1] + r[3] for r in lines)
        return (x0, y0, x1 - x0, y1 - y0), "quote", lines

    def _quote_hits(self, want: str, fresh: bool = False) -> list[tuple]:
        """写着这句话的控件（只看真正显示字的那块：外层分组的说明里也带着整句，量出来只有一点点）。
        整个窗口的字读一遍要两秒多（长评论页一万多个控件），一批标注里每条都重读太慢：读一次记 TEXT_CACHE 秒。"""
        now = time.monotonic()
        cached = getattr(self, "_texts", None)
        if fresh or cached is None or cached[0] is not self._win or now - cached[1] > TEXT_CACHE:
            budget = Budget()
            budget.nodes = FIND_NODES
            items: list[tuple] = []
            for root in self._windows():
                read_tree(root, budget, items)
            texts = [(element, text) for element, _kind, _ in items
                     if isinstance(text := ax.attr(element, "AXValue"), str) and text.strip()]
            self._texts = cached = (self._win, now, [(e, t, collapse_spaces(t), skeleton(t)[0]) for e, t in texts])
        found = [(e, t) for e, t, flat, _b in cached[2] if want in flat]
        if not found:  # 原样对不上：只比字和数字（标点、全角半角不算），再不行看前半句或后半句在不在（模型改了几个字）
            bones = skeleton(want)[0]
            half = max(QUOTE_PIECE, len(bones) // 2)
            pieces = [bones] if len(bones) < QUOTE_PIECE * 2 else [bones, bones[:half], bones[-half:]]
            found = [(e, t) for e, t, _f, b in cached[2]
                     if bones and any(p in b for p in pieces) and quote_span(t, want)]
        return [(t.lstrip().startswith((">", "＞")), len(t), e, t) for e, t in found]

    def found_items(self) -> list[tuple[str, str]]:
        """上一次 find 找到的每一处：（编号, 字），按页面顺序、去掉重复。"""
        return list(self._found)

    def page_text(self) -> str:
        """当前网页（不是网页就是窗口）的全部文字，按页面顺序，连着重复的只留一份：给 extract 交给模型挑。"""
        page = self._page() if self._win is not None and self._web() else None
        budget = Budget()
        budget.nodes = FIND_NODES
        items: list[tuple] = []
        for root in [page] if page is not None else self._windows():
            read_tree(root, budget, items)
        lines: list[str] = []
        for element, kind, _ in items:
            line = " ".join(text_of(element, INPUT_CHARS if kind in INPUTS else TEXT_CHARS).split())
            if line and (not lines or lines[-1] != line):
                lines.append(line)
        return "\n".join(lines)

    def link_url(self, ref: str) -> str:
        """画面上这个链接指向的网址（没有就空）。"""
        element = self._seen.get(ref)
        return "" if element is None or isinstance(element, Spot) else str(ax.attr(element, "AXURL") or "")

    def page_links(self) -> list[str]:
        """网页上全部链接的网址（按页面顺序、去掉重复），不限于画面上列出来的。"""
        page = self._page() if self._win is not None and self._web() else None
        if page is None:
            return []
        urls = (str(ax.attr(e, "AXURL") or "") for e in ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXLink"))
        return list(dict.fromkeys(u for u in urls if u.startswith(("http://", "https://"))))

    def selected(self, ref: str) -> bool | None:
        """这个控件现在是不是选中的那个（排序「最新 / 最热」、标签页）：AXSelected / AXValue，网页上看 class 里的
        active / selected / current。读不出来是 None。"""
        element = self._seen.get(ref)
        if element is None or isinstance(element, Spot):
            return None
        for e in (element, ax.attr(element, "AXParent")):
            if e is None:
                continue
            if ax.attr(e, "AXSelected") is True:
                return True
            classes = " ".join(str(c) for c in (ax.attr(e, "AXDOMClassList") or ())).lower()
            if re.search(r"(^|[\s_-])(active|selected|current|is-on|checked)($|[\s_-])", classes):
                return True
        return False

    def image_url(self, ref: str = "", rect: Rect | None = None) -> str:
        """网页上一张图的地址（原图从这儿下）：编号是图（或包着一张图的链接 / 格子）就用它；
        没编号按屏幕上的框找和它重合最多的图。不是网页的图、读不到回空。"""
        if ref:
            element = self._seen.get(ref)
            if element is None or isinstance(element, Spot):
                return ""
            budget = Budget()
            budget.nodes = IMAGE_KIDS
            for e in ax.walk(element, lambda e: ax.attr(e, "AXRole") == "AXImage", budget=budget):
                url = str(ax.attr(e, "AXURL") or "")
                if url.startswith(IMAGE_URLS):
                    return url
            return ""
        if rect is None:
            return ""
        best, url = IMAGE_OVERLAP, ""
        images = [e for e in self._seen.values() if not isinstance(e, Spot) and ax.attr(e, "AXRole") == "AXImage"]
        page = self._page() if self._win is not None and self._web() else None
        if page is not None:  # 画面上列出来的控件有上限：网页里的图再找一遍
            images += ax.walk(page, lambda e: ax.attr(e, "AXRole") == "AXImage")
        for element in images:
            got = str(ax.attr(element, "AXURL") or "")
            frame = ax.frame_of(element)
            if got.startswith(IMAGE_URLS) and frame is not None and (o := overlap(frame, rect)) > best:
                best, url = o, got
        return url

    def in_sentence(self, rect: Rect) -> bool:
        """屏幕上这一块是不是夹在一句话里的小图（题目、说明里的示意图）：是题目的一部分，不是能操作的东西。
        图有名字时读屏认得出它（AXImage，旁边就是字）；没名字的装饰图读屏会略过，点到的是外面那一行：
        那一行只有一行字高、里面真有一句话（不只是一个「→」这样的符号），也算。
        候选就是那段字自己（滑块上的「→」、按钮上的字）不算：那是能操作的东西。"""
        element = ax.element_at(self._pid, rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
        for _ in range(3):  # 点到的可能是里面一层：往上找几层
            if element is None:
                return False
            role = ax.attr(element, "AXRole")
            frame = ax.frame_of(element)
            if role == "AXImage":
                return ax.inline(element)
            if role == "AXStaticText":
                if frame is not None and overlap(frame, rect) >= IMAGE_OVERLAP:
                    return False  # 框住的就是这段字本身
            elif frame is not None and frame[3] <= LINE_TALL * rect[3]:
                words = "".join(str(ax.attr(c, "AXValue") or "") for c in ax.attr(element, "AXChildren") or []
                                if ax.attr(c, "AXRole") == "AXStaticText")
                return sum(ch.isalnum() for ch in words) >= SENTENCE_CHARS
            element = ax.attr(element, "AXParent")
        return False

    def download_links(self) -> list[tuple[str, str]]:
        """画面上能下载的链接（编号, 网址）：指向文件（看后缀）、视频地址，或者链接上写着「下载」。"""
        out = []
        for ref, element in self._seen.items():
            if isinstance(element, Spot) or ax.attr(element, "AXRole") != "AXLink":
                continue
            url = str(ax.attr(element, "AXURL") or "")
            label = " ".join(str(ax.attr(element, k) or "") for k in ("AXTitle", "AXDescription"))
            if url.startswith(("http://", "https://")) and downloadable(url, label):
                out.append((ref, url))
        return out

    def browser_download(self, url: str) -> None:
        """让助手的浏览器下这个网址（带着网站的登录状态和当前网页作来源页）。"""
        tell_browser(f"cwbrowser://download?url={urllib.parse.quote(url, safe='')}")

    def found(self) -> list[str]:
        """上一次 find 找到的每一段字（按页面顺序、去掉重复）。"""
        return [t for _, t in self._found]

    def listed(self) -> dict[str, str]:
        """这件事里列过的控件（编号 → 当时的字），翻过去的也在。"""
        return self._listed.labels()

    def recall(self, ref: str) -> str | None:
        """翻过去、不在当前画面上的控件：核对还是原来那个，就能接着用这个编号（动手前会先滚过去）。认不回来是 None。"""
        item = self._listed.recall(ref, self._win) if self._win is not None else None
        if item is None:
            return None
        self._seen[ref] = item.element
        self._hits = [(item.element, str(ax.attr(item.element, "AXRole") or ""), False)]  # 接下来再看画面也列着它
        return item.label

    def _element(self, ref: str):
        element = self._seen.get(ref)
        if element is None:
            raise LiveError(f"画面上没有 {ref} 了，界面可能变了")
        return element

    def rect(self, ref: str) -> Rect | None:
        return ax.frame_of(self._seen[ref]) if ref in self._seen else None
