"""读控件：给模型看的控件、找字、字在屏幕上的位置、网页正文和链接"""

from __future__ import annotations

import re
import time
import urllib.parse
from contextlib import suppress

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.io.mac.ax import (
    _ROLES,
    _apart,
    _Budget,
    _line_rects,
    _read_tree,
    _Spot,
    _text_of,
    _toggle_mark,
    _walk,
    _within,
)
from cyber_worker.flow.io.mac.scrolling import (
    _area_name,
    _in_view,
    _scroll_place,
    _scroller_of,
)
from cyber_worker.flow.io.mac.web import (
    OWN_BROWSER,
    QUOTE_PIECE,
    SAFARI,
    _flat,
    _skeleton,
    _tell_browser,
    downloadable,
    host_of,
    quote_span,
)
from cyber_worker.flow.live import BLIND_CHARS, LiveError, Rect
from cyber_worker.flow.locator.text import normalize
from cyber_worker.flow.vision.change import where_in

SPOTS_MAX = 60  # 一个画面最多列这么多个认出来的东西


SPOT_MIN = 6.0  # 小于这么多点的框不要（检测模型偶尔给出的碎点）


MIN_CHAR_W = 3  # 量出来的几行加起来，平均每个字至少这么宽（点），不然当量错了


TEXT_CACHE = 30.0  # 画面标注找字时，整个窗口的字记多久（秒）


_INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}


ADDRESS_LABEL = "地址和搜索"  # 自己的浏览器地址栏的 aria-label（browser/chrome.html）


TAB_TITLE_CHARS = 30  # 「当前画面」里每个标签页的名字最多带几个字


FIND_NODES = 20000  # find 读整个窗口最多看多少个控件（实测 1180 集的网页 3656 个，0.13 秒）


FIND_NEST = 3  # 嵌在已找到的控件里几层以内、字又一样的，算同一处


# find 的 role：照 ARIA / Playwright getByRole 的叫法
FIND_ROLES = {"link": {"AXLink"}, "button": {"AXButton", "AXPopUpButton", "AXMenuButton"}, "textbox": _INPUTS,
              "checkbox": {"AXCheckBox"}, "radio": {"AXRadioButton"}, "menuitem": {"AXMenuItem"}, "text": {"AXStaticText"}}


SCROLL_AREAS = 3  # 画面描述里最多说几块滚动区域滚到了哪


SCROLL_SHARE = 0.1  # 占窗口面积这么多以上的滚动区域才说（小下拉框、输入框里的不说）


MAX_ELEMENTS = 80  # 只给模型看这么多，够用又省


LABEL_CHARS = 60  # 按钮每项给模型多少字


TEXT_CHARS = 400  # 一段文字给多少：评论、棋盘这类一大段，截在 60 字就看不到后半截（贪吃蛇的果子在后几行）


INPUT_CHARS = 1500  # 输入框、大块文字


class ReadMixin:
    """MacApp 的一部分（mixin）：读控件：给模型看的控件、找字、字在屏幕上的位置、网页正文和链接"""

    def _spots(self) -> list[tuple[_Spot, str]]:
        """截图上找到的能点的东西 + 框里认出的字（认不出写「图标」），全局坐标（点）。"""
        try:
            shot, (x0, y0, w, _h) = self.capture(), self._bounds()
        except LiveError:
            return []
        k = shot.shape[1] / w  # 截图像素 / 点
        texts = []
        if self._ocr is not None:
            with suppress(Exception):
                texts = self._ocr(shot)
        out = []
        for bx, by, bw, bh, _score in self._detect.detect(shot, scale=k)[:SPOTS_MAX]:
            if bw / k < SPOT_MIN or bh / k < SPOT_MIN:
                continue
            inside = [t.text for t in texts if bx <= t.x + t.w / 2 <= bx + bw and by <= t.y + t.h / 2 <= by + bh]
            label = " ".join(inside).strip()[:LABEL_CHARS] or "图标"
            rect = (x0 + bx / k, y0 + by / k, bw / k, bh / k)
            where = where_in(rect, (x0, y0, w, _h))  # 没有字的只能说在哪：「图标（右上方）」
            out.append((_Spot(rect, label), f"图标（{where}）" if label == "图标" else label))
        out = _apart(out)
        out.sort(key=lambda it: (round(it[0].rect[1] / 20), it[0].rect[0]))  # 按屏幕顺序：从上到下、从左到右
        return out

    def _spot_ref(self, spot: _Spot) -> str:
        """同一个位置的东西下次还是同一个编号（大致同一块，挪了几点也算）。"""
        key = ("spot", round(spot.rect[0] / 8), round(spot.rect[1] / 8), round(spot.rect[2] / 8), round(spot.rect[3] / 8))
        return self._refs.setdefault(key, f"e{len(self._refs) + 1}")

    def _name_of(self, box: Rect, win: Rect) -> str:
        """这块是什么：先问那个位置的控件叫什么；问不到说方位（「右下方」）。"""
        el = ax._element_at(self._pid, box[0] + box[2] / 2, box[1] + box[3] / 2)
        for _ in range(4):  # 往上找一层有名字的（按钮里的图标没名字，按钮有）
            if el is None:
                break
            label = str(ax._attr(el, "AXTitle") or ax._attr(el, "AXDescription") or "").strip()
            if label and len(label) <= 20:
                return f"「{label}」那块"
            el = ax._attr(el, "AXParent")
        return f"{where_in(box, win)}那块"

    def _web(self) -> bool:
        return self._now.get("bundle") in (OWN_BROWSER, SAFARI)

    def where(self) -> tuple[str, str]:
        """现在用的是哪个程序（bundle id）、哪个网站（host，不是浏览器就空）：保密内容只能填回给它的地方。"""
        bundle = str(self._now.get("bundle") or "")
        if not self._web() or self._win is None:
            return bundle, ""
        if bundle == OWN_BROWSER:  # 自己的浏览器：地址栏里就是当前标签页的网址
            found = _walk(self._win, lambda e: ax._attr(e, "AXRole") == "AXTextField"
                          and ax._attr(e, "AXDescription") == ADDRESS_LABEL)
            url = str(ax._attr(found[0], "AXValue") or "") if found else ""
        else:  # Safari 的地址栏常只写域名：读网页区域自己的网址
            found = _walk(self._win, lambda e: ax._attr(e, "AXRole") == "AXWebArea"
                          and str(ax._attr(e, "AXURL") or "").startswith(("http://", "https://")))
            url = str(ax._attr(found[0], "AXURL") or "") if found else ""
        return bundle, host_of(url)

    def _read(self, visible: bool = False) -> list[tuple]:
        """读控件树。visible=True 只读画面上看得见的（给模型看的「当前画面」），画面外有什么记在 self._away。"""
        budget = _Budget()
        out: list[tuple] = []
        away: dict | None = {} if visible else None
        for window in self._windows():
            _read_tree(window, budget, out, away=away)
        self._complete = not budget.cut
        if away is not None:
            self._away = away
        return out

    def _matches(self, element, role: str) -> bool:
        return normalize(self._wanted) in normalize(_text_of(element, INPUT_CHARS if role in _INPUTS else LABEL_CHARS))

    def elements(self) -> list[tuple[str, str]]:
        """给模型看的控件。放不下时：正在输入的和 find 找到的最优先，然后弹窗里的、能操作的、普通文字；显示时还按屏幕顺序。"""
        if self._win is None or self._gone():  # 没有在用的程序（或刚被关掉）：画面是空的，要用就重新打开
            return []
        self._keep_on_screen()
        self._new_page()
        found = self._read(visible=True)  # 只给看得见的（像浏览器助手只看视口）：长网页滚到哪，看到的就是哪
        listed = {item[0] for item in found}
        found += [hit for hit in self._hits if hit[0] not in listed]  # find 找到的画面外的也列上，点它时会先滚过去
        focused = ax._attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")

        def rank(item) -> int:
            element, role, urgent = item[1]
            if element == focused or (self._wanted and self._matches(element, role)):
                return 0
            return 1 if urgent else 3 if role == "AXStaticText" else 2

        ranked = sorted(enumerate(found), key=rank)
        chosen: list[tuple[int, object, str, str]] = []
        looked = 0
        for at, (element, role, _urgent) in ranked:
            if len(chosen) >= MAX_ELEMENTS:
                break
            looked += 1
            # 大块文字（比如系统信息的详情）截短了就读不到内容
            text = _text_of(element, INPUT_CHARS if role in _INPUTS else TEXT_CHARS if role == "AXStaticText" else LABEL_CHARS)
            if text or role in _INPUTS:
                chosen.append((at, element, role, text))
        self._hidden = len(found) - looked
        self._seen = {}
        out = []
        for _at, element, role, text in sorted(chosen, key=lambda c: c[0]):
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            if role in _INPUTS:  # 点中输入框界面不会变：写明白，不然模型以为没点上
                text = f"{_ROLES[role]}{'（已选中）' if element == self._input else ''}：{text}"
            out.append((ref, f"{text}{_toggle_mark(element, role)}"))
        self._groups = ax._group(self._seen)
        if self._detect is not None and sum(len(t.strip()) for _r, t in out) < BLIND_CHARS:
            # 读不到控件的程序（游戏、画布）：在截图上找能点的东西，同样编号，点它就是点那个位置
            for spot, label in self._spots():
                ref = self._spot_ref(spot)
                self._seen[ref] = spot
                out.append((ref, label))
        return out

    def groups(self) -> dict[str, int]:
        """编号 → 第几组：同一条帖子、同一行里的字和按钮是一组。模型才分得清「评论」按钮是谁那条的。"""
        return dict(self._groups)

    def scroll_note(self) -> str:
        """画面上主要的几块可滚动区域滚到了哪：读系统滚动条的位置（macOS 平时把滚动条藏起来，截图里常看不到，
        这里不看图也读得到）。到没到底由程序说，模型不用猜。读不到滚动条的不说。"""
        win = ax._rect(self._win) if self._win is not None else None
        areas = [(e, r) for e, r in self._away.get("areas") or [] if win and r[2] * r[3] >= SCROLL_SHARE * win[2] * win[3]]
        if not areas:
            return ""
        areas.sort(key=lambda x: -x[1][2] * x[1][3])
        out = []
        for element, rect in areas[:SCROLL_AREAS]:
            where = _scroll_place(element)
            if where is None:
                continue
            if "放得下" in where and (self._away.get("above") or self._away.get("below")):
                # 这一块自己不滚，可里面有内容在画面外（网页里的小滚动框，辅助功能不单独给它滚动条）
                more = "和".join(w for w, k in (("上面", "above"), ("下面", "below")) if self._away.get(k))
                where = f"：外面这层不滚，但里面的内容{more}还有（滚动时对着内容滚，到没到头看画面变不变）"
            ref = "" if self._is_page(element) else next(
                (r for r, e in self._seen.items() if (b := ax._rect(e)) is not None and _within(b, rect)), "")
            out.append(f"{_area_name(element)}{f'（{ref} 所在那块）' if ref else ''}{where}")
        return ("滚动位置：" + "；".join(out)) if out else ""

    def _is_page(self, area) -> bool:
        page = self._page()
        return page is not None and _scroller_of(page) == area

    def screen_note(self) -> str:
        """当前画面没列全时要告诉模型：不说的话，它会以为没有。"""
        notes = [note] if (note := self.focus_note()) else []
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
        roots = [self._block(within)] if within else self._windows()
        budget = _Budget()
        budget.nodes = FIND_NODES  # 找东西要读全：长网页几千项，读一遍也只要零点几秒
        items: list[tuple] = []
        for root in roots:
            _read_tree(root, budget, items)
        hits, found = [], []
        kept: dict = {}  # 已经算过的控件 → 它的字：嵌在里面、字又一样的（链接里的那段字）不再算一处
        for element, kind, urgent in items:
            if roles is not None and kind not in roles:
                continue
            # 要交回原文（链接、价格行）：按段落的长度读，按钮的 60 字会把链接截断
            shown = _text_of(element, INPUT_CHARS if kind in _INPUTS else TEXT_CHARS)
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
                up = ax._attr(up, "AXParent")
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
            if normalize(within) and normalize(within) in normalize(_text_of(element)):
                return ax._attr(element, "AXParent") or element
        raise LiveError(f"没找到「{within}」这一块，within 写它的编号或那一块里的一段字")

    def text_bounds(self, quote: str, reveal: bool = False) -> tuple[Rect, str, list[Rect]] | None:
        """一句话在屏幕上的位置（画面标注用）：（外框, "quote", 每一行的范围）是那几行字本身；
        拿不到一段字的范围就是写着它的整块控件（外框, "box", []）。reveal=True 先把它滚进画面。
        同一句出现好几次（回复里引用了原话，「>」开头）时用原话那一份。找不到、不在画面上是 None。"""
        want = _flat(quote)
        if not want or self._win is None:
            return None
        hits = self._quote_hits(want)
        if hits and not all(quote_span(str(ax._attr(e, "AXValue") or ""), quote) for *_, e, _t in hits):
            hits = self._quote_hits(want, fresh=True)  # 记下的字对不上了（网页变了）：重读
        if not hits:
            return None
        _quoted, _size, element, text = min(hits, key=lambda h: h[:2])  # 原话优先（引用的那份排后面），再挑最贴近的一块
        if reveal:
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            self.reveal(ref)
        rect = ax._rect(element)
        if rect is None or not _in_view(rect, element):
            return None
        span = quote_span(text, quote)
        lines = _line_rects(element, *span) if span else []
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
            budget = _Budget()
            budget.nodes = FIND_NODES
            items: list[tuple] = []
            for root in self._windows():
                _read_tree(root, budget, items)
            texts = [(element, text) for element, _kind, _ in items
                     if isinstance(text := ax._attr(element, "AXValue"), str) and text.strip()]
            self._texts = cached = (self._win, now, [(e, t, _flat(t), _skeleton(t)[0]) for e, t in texts])
        found = [(e, t) for e, t, flat, _b in cached[2] if want in flat]
        if not found:  # 原样对不上：只比字和数字（标点、全角半角不算），再不行看前半句或后半句在不在（模型改了几个字）
            bones = _skeleton(want)[0]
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
        budget = _Budget()
        budget.nodes = FIND_NODES
        items: list[tuple] = []
        for root in [page] if page is not None else self._windows():
            _read_tree(root, budget, items)
        lines: list[str] = []
        for element, kind, _ in items:
            line = " ".join(_text_of(element, INPUT_CHARS if kind in _INPUTS else TEXT_CHARS).split())
            if line and (not lines or lines[-1] != line):
                lines.append(line)
        return "\n".join(lines)

    def link_url(self, ref: str) -> str:
        """画面上这个链接指向的网址（没有就空）。"""
        element = self._seen.get(ref)
        return "" if element is None or isinstance(element, _Spot) else str(ax._attr(element, "AXURL") or "")

    def download_links(self) -> list[tuple[str, str]]:
        """画面上能下载的链接（编号, 网址）：指向文件（看后缀）、视频地址，或者链接上写着「下载」。"""
        out = []
        for ref, element in self._seen.items():
            if isinstance(element, _Spot) or ax._attr(element, "AXRole") != "AXLink":
                continue
            url = str(ax._attr(element, "AXURL") or "")
            label = " ".join(str(ax._attr(element, k) or "") for k in ("AXTitle", "AXDescription"))
            if url.startswith(("http://", "https://")) and downloadable(url, label):
                out.append((ref, url))
        return out

    def browser_download(self, url: str) -> None:
        """让助手的浏览器下这个网址（带着网站的登录状态和当前网页作来源页）。"""
        _tell_browser(f"cwbrowser://download?url={urllib.parse.quote(url, safe='')}")

    def found(self) -> list[str]:
        """上一次 find 找到的每一段字（按页面顺序、去掉重复）。"""
        return [t for _, t in self._found]

    def _element(self, ref: str):
        element = self._seen.get(ref)
        if element is None:
            raise LiveError(f"画面上没有 {ref} 了，界面可能变了")
        return element

    def rect(self, ref: str) -> Rect | None:
        return ax._rect(self._seen[ref]) if ref in self._seen else None
