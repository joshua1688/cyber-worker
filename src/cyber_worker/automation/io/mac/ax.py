"""读控件树（Accessibility）：控件的属性、位置、按一下，按屏幕顺序收集给模型看的控件。"""

from __future__ import annotations

import re
import time
from contextlib import suppress

import HIServices as AX

from cyber_worker.automation.agent.labels import FOLDED, UNFOLDED
from cyber_worker.automation.live import TOGGLE_OFF, TOGGLE_ON, Rect


class Spot:
    """截图上认出来的一个能点的东西（程序读不到控件时，检测模型找的）：只有位置和看得到的字，点它就是点那个位置。"""
    __slots__ = ("label", "rect", "tap")

    def __init__(self, rect: Rect, label: str, tap: Rect | None = None) -> None:
        self.rect, self.label = rect, label
        self.tap = tap or rect  # 点哪一块：里面的图标或字；正中间被别的东西盖住时，是它露出来的那一截


def apart(items: list[tuple[Spot, str]]) -> list[tuple[Spot, str]]:
    """同一处有几个没字的图标时名字一样（「图标（右上方）」），模型说不清是哪个：按顺序补上第几个。
    排得横就左右数（在右边从右数），排得竖就从上数。"""
    groups: dict[str, list[int]] = {}
    for i, (_spot, name) in enumerate(items):
        groups.setdefault(name, []).append(i)
    out = list(items)
    for name, idx in groups.items():
        if len(idx) < 2 or not name.startswith("图标（"):
            continue
        rects = [items[i][0].rect for i in idx]
        cx = [r[0] + r[2] / 2 for r in rects]
        cy = [r[1] + r[3] / 2 for r in rects]
        where = name[3:-1]
        if max(cx) - min(cx) >= max(cy) - min(cy):
            side = "右" if "右" in where else "左"
            order = sorted(range(len(idx)), key=lambda j: -cx[j] if side == "右" else cx[j])
        else:
            side, order = "上", sorted(range(len(idx)), key=lambda j: cy[j])
        for n, j in enumerate(order, start=1):
            out[idx[j]] = (items[idx[j]][0], f"图标（{where}，从{side}数第 {n} 个）")
    return out


def attr(element, name):
    if isinstance(element, Spot):  # 截图上认出来的东西没有辅助功能属性
        return None
    err, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


def utf16_index(text: str, units: int) -> int | None:
    """系统给的位置按 UTF-16 数（表情符号占两格），换成字符串里的位置。"""
    count = 0
    for i, ch in enumerate(text):
        if count == units:
            return i
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(text) if count == units else None


def selection(element, text: str, empty: bool = False) -> tuple[int, int] | None:
    """输入框里选中的那段（开头, 长度）；没选中、读不到或对不上框里的字就是 None。

    empty=True 时没选中也返回光标位置 (位置, 0)。
    """
    value = attr(element, "AXSelectedTextRange")
    if value is None:
        return None
    ok, picked = AX.AXValueGetValue(value, AX.kAXValueCFRangeType, None)
    if not ok:
        return None
    location, length = picked
    start, end = utf16_index(text, location), utf16_index(text, location + length)
    if start is None or end is None or (end == start and not empty):
        return None
    return start, end - start


class Budget:
    """读一次控件树最多花多少：卡住的程序、特别大的界面不能让助手一直等。"""

    def __init__(self) -> None:
        self.nodes, self.deadline, self.cut = WALK_NODES, time.monotonic() + WALK_SECONDS, False

    def take(self) -> bool:
        self.nodes -= 1
        if self.nodes < 0 or time.monotonic() > self.deadline:
            self.cut = True
        return not self.cut


class Look(list):
    """读到的一屏字。whole = False：读到一半被时间 / 数量上限截断了，后面的没读到。"""

    whole: bool = True


def differs(before: list, after: list) -> bool:
    """画面是不是真的变了。读全的两次直接比；有一次被截断，只比两次都读到的前面那段：
    后面没读到的不知道，长短不同也不算变（不然没按上的也会被当成按上了）。"""
    if getattr(before, "whole", True) and getattr(after, "whole", True):
        return before != after
    n = min(len(before), len(after))
    return before[:n] != after[:n]


def secure(element) -> bool:
    """密码框（网页的 type=password、原生的安全输入框）：读回来的不是真的字。"""
    return "AXSecureTextField" in (attr(element, "AXRole"), attr(element, "AXSubrole"))


WEB_DIALOG = "web-dialog"  # 助手的浏览器给网页弹的提示、确认、填写框起的标识（browser.swift 的 ask）


def children(element, role=None) -> list:
    """往下走的那几项。窗口上挂着网页弹的框时只看那个框：网页停住了，问它一项就要等满一次超时。"""
    kids = attr(element, "AXChildren") or []
    if (role or attr(element, "AXRole")) != "AXWindow":
        return kids
    return [k for k in kids if attr(k, "AXRole") == "AXSheet" and attr(k, "AXIdentifier") == WEB_DIALOG] or kids


def walk(element, want, depth=0, out=None, budget=None):
    out = [] if out is None else out
    budget = budget or Budget()
    if depth > MAX_DEPTH or not budget.take():
        return out
    AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
    if want(element):
        out.append(element)
    for child in children(element):
        walk(child, want, depth + 1, out, budget)
    return out


def intersect(a: Rect, b: Rect) -> Rect | None:
    x, y = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x, y, right - x, bottom - y) if right > x and bottom > y else None


def holds_children(element, rect: Rect) -> bool:
    """它的框装得下自己的内容吗（看第一个和最后一个）：网页里常有高度很小、内容溢出到外面的容器，
    只看它自己的框会把画面上的内容当成看不见的。装不下就不能按它的框跳过。"""
    kids = attr(element, "AXChildren") or []
    for kid in (kids[0], kids[-1]) if kids else ():
        box = frame_of(kid)
        if box is not None and box[2] > 0 and box[3] > 0 and not rect_within(box, rect):
            return False
    return True


def read_tree(element, budget, out, urgent=False, depth=0, away=None, clip=None) -> None:
    """按屏幕顺序收集能给模型看的控件：（控件, 角色, 是不是在弹窗里）。
    away 给了（一个字典）就只收看得见的：整个在滚动区域可见部分外面的，连同里面的都跳过，
    并记下上面 / 下面有被跳过的（away["above"] / away["below"]），以及路过的滚动区域（away["areas"]：(区域, 框)）。"""
    if depth > MAX_DEPTH or not budget.take():
        return
    AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
    role = attr(element, "AXRole")
    if away is not None:
        rect = frame_of(element) if clip is not None or role == "AXScrollArea" else None
        if clip is not None and rect is not None and rect[2] > 0 and rect[3] > 0 and intersect(rect, clip) is None \
                and holds_children(element, rect):
            if rect[1] + rect[3] <= clip[1]:
                away["above"] = True
            elif rect[1] >= clip[1] + clip[3]:
                away["below"] = True
            return
        if role == "AXScrollArea" and rect is not None:  # 里面的只有落在这块可见部分里的才看得见
            away.setdefault("areas", []).append((element, rect))
            clip = intersect(rect, clip) if clip is not None else rect
            if clip is None:
                return
    urgent = urgent or role in SHEETS or (role == "AXWindow" and attr(element, "AXSubrole") in DIALOGS)
    if role in ROLES or web_control(element, role) or (role == "AXImage" and (inline(element) or content_image(element))):
        out.append((element, role, urgent))
    if role == "AXMenuItem" and not attr(element, "AXSelected"):  # 没展开的子菜单：屏幕上没有
        return
    if role == "AXColumn":  # 表格按行列过一遍了，按列再列一遍是重复的，表一大就把别的内容挤出去
        return
    if role == "AXDateTimeArea":  # 里面是年月日一格格和中间的「/」：整个当一个框列
        return
    for child in children(element, role):
        read_tree(child, budget, out, urgent, depth + 1, away, clip)


def web_control(element, role: str) -> bool:
    """只有网页上才列的：日期 / 时间框、滑块、折叠标题（别的程序里没名字的滑块、三角太多）。"""
    if role == "AXDisclosureTriangle":
        return attr(element, "AXSubrole") == "AXSummary"
    return role in ("AXDateTimeArea", "AXSlider") and attr(element, "AXDOMIdentifier") is not None


def can_press(element) -> bool:
    """它自己说能不能「按」：网页上不能按的（普通文字、折叠标题）叫它按，也照样回报按了，其实什么都没发生。"""
    err, names = AX.AXUIElementCopyActionNames(element, None)
    return bool(err) or "AXPress" in (names or ())


NAMED_BY_CHILD = {"AXLink", "AXButton", "AXDisclosureTriangle"}  # 名字就是里面那段字的控件


def names_parent(element, role: str) -> bool:
    """这段字（或图）只是在复述它所在链接、按钮的名字：控件已经列了这个名字，再列一遍只占位置。"""
    if role not in ("AXStaticText", "AXImage"):
        return False
    parent = attr(element, "AXParent")
    if parent is None or attr(parent, "AXRole") not in NAMED_BY_CHILD:
        return False
    mine = text_of(element)
    return bool(mine) and mine == text_of(parent)


def inline(element) -> bool:
    """图片夹在一句话里（同一层旁边就是字，「把 [图] 拖进圈里」）：它是这句话的一部分，要列给模型，不然模型只看到
    「把 拖进圈里」就去猜。页面上单独的配图、图标不列（太多，挤掉别的）。"""
    parent = attr(element, "AXParent")
    return parent is not None and any(attr(c, "AXRole") == "AXStaticText" for c in attr(parent, "AXChildren") or [])


CONTENT_SIDE = 48  # 两边都有这么大（点）的图是内容（照片、配图），比这小的多半是图标


def content_image(element) -> bool:
    """单独的配图、照片（不是小图标）：要列给模型，一条条带图的内容（动态、商品）才知道每条有几张图。"""
    rect = frame_of(element)
    return rect is not None and rect[2] >= CONTENT_SIDE and rect[3] >= CONTENT_SIDE


def rect_within(inner: Rect, outer: Rect) -> bool:
    return (inner[0] >= outer[0] and inner[1] >= outer[1]
            and inner[0] + inner[2] <= outer[0] + outer[2] and inner[1] + inner[3] <= outer[1] + outer[3])


def ax_press(element) -> str:
    """AXPress，点到按钮里的字就往上找能按的。"pressed" 发出去了；"busy" 程序没答复，可能已经按了；"" 确实没按上。"""
    for _ in range(3):
        err = AX.AXUIElementPerformAction(element, "AXPress")
        if err == 0:
            return "pressed"
        if err == AX_BUSY:
            return "busy"
        element = attr(element, "AXParent")
        if element is None:
            break
    return ""


def toggle_mark(element, role) -> str:
    """勾选框、单选框现在的状态：字不变，只有状态变，不写出来就看不出按没按上。"""
    if role not in TOGGLES:
        return ""
    value = attr(element, "AXValue")
    return TOGGLE_ON if value == 1 else TOGGLE_OFF if value == 0 else ""


def grey_mark(element, role) -> str:
    """按不了的控件（约满的时间、已售的座位、还没填完时的「提交」）：不写出来，模型会一遍遍点它。"""
    return GREYED if role in PRESSABLE and attr(element, "AXEnabled") is False else ""


def state_of(element) -> object | None:
    """按一下就该变的状态：勾没勾、展没展开。没有这种状态的是 None（按了有没有用要看画面）。"""
    role = attr(element, "AXRole")
    if role == "AXCheckBox":  # 单选框本来就选着的，再按不变
        return attr(element, "AXValue")
    return bool(attr(element, "AXExpanded")) if fold_mark(element, role) else None


def fold_mark(element, role) -> str:
    """网页上能收起、展开的（折叠的一段、更多、菜单按钮）：收着的不写明，模型会以为里面的内容页面上没有。
    AXExpanded 谁都读得出 False，名单里真有这一项的才是能展开的。"""
    if role not in FOLDABLE:
        return ""
    err, names = AX.AXUIElementCopyAttributeNames(element, None)
    if err or "AXExpanded" not in (names or ()):
        return ""
    return UNFOLDED if attr(element, "AXExpanded") else FOLDED


def inside(bounds, x: float, y: float) -> bool:
    return bounds["X"] <= x < bounds["X"] + bounds["Width"] and bounds["Y"] <= y < bounds["Y"] + bounds["Height"]


def frame_of(element) -> Rect | None:
    if isinstance(element, Spot):
        return element.rect
    pos, size = attr(element, "AXPosition"), attr(element, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
    ok2, s = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else None


def range_rect(element, start: int, length: int) -> Rect | None:
    """一段字（按 UTF-16 数的开头、长度）在屏幕上的范围：参数化属性 AXBoundsForRange，不支持就是 None。"""
    rng = AX.AXValueCreate(AX.kAXValueCFRangeType, (start, length))
    err, value = AX.AXUIElementCopyParameterizedAttributeValue(element, "AXBoundsForRange", rng, None)
    if err != 0 or value is None:
        return None
    ok, r = AX.AXValueGetValue(value, AX.kAXValueCGRectType, None)
    if not ok or r.size.width <= 0 or r.size.height <= 0:
        return None
    return (r.origin.x, r.origin.y, r.size.width, r.size.height)


def caret_rect(element) -> Rect | None:
    """输入光标在屏幕上的位置（宽是 0）：前一个字的右边。没有光标、不支持就是 None。"""
    value = attr(element, "AXSelectedTextRange")
    if value is None:
        return None
    ok, picked = AX.AXValueGetValue(value, AX.kAXValueCFRangeType, None)
    end = sum(picked) if ok else 0
    r = range_rect(element, end - 1, 1) if end > 0 else None
    return (r[0] + r[2], r[1], 0.0, r[3]) if r else None


LINE_CHARS = 600  # 一句话最多量这么多个字的位置（再长的只量前面这些）


def line_rects(element, start: int, length: int) -> list[Rect]:
    """一段字每一行的范围：一个字一个字量位置，同一行的合起来。
    一段跨行的字整段去问，系统给的是整块控件的框（实测网页里两行都占满全宽），所以要按字量。"""
    lines: list[list[float]] = []
    for i in range(min(length, LINE_CHARS)):
        r = range_rect(element, start + i, 1)
        if r is None:
            continue
        x, y, w, h = r
        line = next((ln for ln in lines if abs(ln[1] - y) < max(ln[3], h) / 2), None)
        if line is None:
            lines.append([x, y, w, h])
        else:
            right = max(line[0] + line[2], x + w)
            line[0] = min(line[0], x)
            line[2] = right - line[0]
            line[3] = max(line[3], h)
    return [tuple(ln) for ln in sorted(lines, key=lambda ln: ln[1])]


ROLES = {"AXButton": "", "AXLink": "", "AXCheckBox": "", "AXRadioButton": "", "AXPopUpButton": "", "AXMenuButton": "",
          "AXMenuItem": "",
          "AXStaticText": "", "AXTextField": "输入框", "AXTextArea": "输入框", "AXSearchField": "输入框", "AXComboBox": "输入框"}


TOGGLES = {"AXCheckBox", "AXRadioButton"}


PRESSABLE = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXMenuItem", *TOGGLES}
FOLDABLE = {"AXButton", "AXDisclosureTriangle", "AXLink"}
GREYED = "（灰的，按不了）"


SHEETS = {"AXSheet", "AXPopover", "AXMenu"}


DIALOGS = {"AXDialog", "AXSystemDialog", "AXFloatingWindow"}


WALK_NODES = 4000  # 读一次控件树最多看多少个


WALK_SECONDS = 3.0  # 读一次控件树最多花多久


MAX_DEPTH = 25


AX_TIMEOUT = 1.0  # 问程序一件事最多等多久（系统默认 6 秒）


# 给「整个系统」这个控件设的上限管这个进程里所有的问话：没单独设过的（程序本身、往外找的上级）也不会一等 6 秒；
# 比单个控件宽一点，刚启动的程序头一下答得慢
APP_TIMEOUT = 2.0
AX.AXUIElementSetMessagingTimeout(AX.AXUIElementCreateSystemWide(), APP_TIMEOUT)


AX_BUSY = -25204  # kAXErrorCannotComplete：程序没答复。按钮可能已经按了（比如它弹出了一个要等的对话框），不算没按上


URL_CHARS = 500  # 截断处正好在一个网址中间：网址留完整，最多到这么长（半截的地址打不开）


_URL = re.compile(r"https?://[^\s<>\"'，。；、（）「」]+")


def clip(text: str, limit: int) -> str:
    """超过 limit 的截断，写明没显示完；不从网址中间断开。"""
    if len(text) <= limit:
        return text
    cut = next((m.end() for m in _URL.finditer(text) if m.start() < limit < m.end() <= m.start() + URL_CHARS), limit)
    return text if cut >= len(text) else text[:cut] + "…（没显示完）"


def text_of(element, limit: int = 60) -> str:
    for name in ("AXValue", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        value = attr(element, name)
        if isinstance(value, str) and value.strip():
            return clip(" ".join(value.split()), limit)
    return ""


GROUP_MAX = 8  # 一组最多几项：再多就是整个列表，不算一条


GROUP_UP = 6  # 往外找几层


def group(seen: dict, tables: list | None = None) -> dict[str, int]:
    """每一项往外找：第一个把两项以上（又不太多）包在一起的那层，就是它所在的那一条。
    给了 tables，路上碰到的表格放进去。"""
    chains = {}
    for ref, element in seen.items():
        chain, at = [], element
        for _ in range(GROUP_UP):
            at = attr(at, "AXParent")
            role = attr(at, "AXRole") if at is not None else None
            if at is None or role in ("AXWindow", "AXWebArea", "AXApplication"):
                break
            if tables is not None and role == "AXTable" and at not in tables:
                tables.append(at)
            chain.append(at)
        chains[ref] = chain
    count: dict = {}
    for chain in chains.values():
        for at in chain:
            count[at] = count.get(at, 0) + 1
    ids: dict = {}
    out = {}
    for ref, chain in chains.items():
        fits = [at for at in chain if 2 <= count[at] <= GROUP_MAX]
        row = next((at for at in fits if attr(at, "AXRole") == "AXRow"), None)  # 表格：一整行是一条，不按格子分
        box = row or (fits[0] if fits else None)
        if box is not None:
            out[ref] = ids.setdefault(box, len(ids) + 1)
    if len(out) * 2 >= len(seen):
        return out
    return group_by_layout(seen)  # 网页常把一条帖子的外框省掉：按排版分，挨得紧的是一条


def group_by_layout(seen: dict) -> dict[str, int]:
    """按屏幕顺序：和上一项同一行、或者上下几乎贴着（空隙不到半行），就是同一条；空出一截就是下一条。"""
    rects = {ref: frame_of(e) for ref, e in seen.items()}
    heights = sorted(r[3] for r in rects.values() if r and r[3] > 0)
    if not heights:
        return {}
    line = heights[len(heights) // 2]
    out, gid, last = {}, 0, None
    for ref in seen:
        r = rects[ref]
        if r is None:
            continue
        overlap = 0 if last is None else min(r[1] + r[3], last[1] + last[3]) - max(r[1], last[1])
        same_line = last is not None and overlap >= 0.5 * min(r[3], last[3])
        if last is None or (not same_line and r[1] >= last[1] + last[3] + line * 0.5):
            gid += 1
        out[ref] = gid
        last = r if last is None or r[1] + r[3] >= last[1] + last[3] else last
    return out if gid > 1 else {}


def element_at(pid: int, x: float, y: float):
    """屏幕上这一点是这个程序的哪个控件（hit testing）。"""
    with suppress(Exception):
        err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(pid), x, y, None)
        if err == 0:
            return el
    return None
