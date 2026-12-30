"""设备上的控件树：手机端常驻的小服务（ui_tree_server）连一次 UiAutomation，之后每读一次约 10 毫秒
（uiautomator dump 每次要 2 秒）。读不到就返回 None，调用方改用截图认。坐标是设备当前方向的像素。"""
from __future__ import annotations

import contextlib
import html
import json
import random
import re
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from cyber_worker.automation.io.android import res_names
from cyber_worker.automation.io.android.adb import Adb, AdbError

JAR = Path(__file__).parent / "ui_tree_server" / "ui-tree-server.jar"
REMOTE = "/data/local/tmp/cw-ui-tree-server.jar"
MAIN = "cw.uitree.UiTreeServer"
CONNECT_TRIES, CONNECT_GAP = 40, 0.1
READ_TIMEOUT = 5.0
RETRY_FIRST, RETRY_AFTER = 3.0, 60.0  # 秒：读不了时隔这么久再试（中间用截图），接着还不行就加倍，最多隔这么久

CLICKABLE, LONG_CLICKABLE, EDITABLE, CHECKABLE, CHECKED, SELECTED, FOCUSED, SCROLLABLE, DISABLED, PASSWORD, \
    SCROLL_UP, SCROLL_DOWN, SCROLL_LEFT, SCROLL_RIGHT, SLIDER, BACKWARD, FORWARD = \
    (1 << i for i in range(17))  # 和 UiTreeServer.java 一致
ACTIONABLE = CLICKABLE | LONG_CLICKABLE | EDITABLE | CHECKABLE

INPUT_METHOD, SYSTEM, ACCESSIBILITY_OVERLAY = 2, 3, 4  # AccessibilityWindowInfo 的窗口类型
BAR_SHARE = 0.3      # 系统窗口矮于屏幕这么多是状态栏、导航条，不列
SCRIM_SHARE, DIALOG_SHARE = 0.9, 0.6  # 弹窗的遮罩至少铺满画面这么多；里面的内容最多占遮罩这么多
STRIP_SHARE = 0.1    # 比画面高的这么多还矮的，才算一条（搜索栏、标题栏）
BACKDROP_SHARE = 0.5  # 盖住屏幕这么多的可点控件是底板，不当成一个按钮
LABEL_CHARS = 60
TEXT_CHARS = 400
PICKER_KIND = re.compile("picker|wheel", re.I)
MIN_SIDE = 12        # 像素：更小的不列
TAP_SIDE = 40        # 像素：露出来的一截至少这么宽、这么高才点得准
SAME_SPAN = 0.9      # 按钮里没写字的一层和它一样宽（高）到这么多，算同一个按钮
BLANK_SHARE = 0.25   # 空白的一块占屏幕这么多，才值得改用截图认
WEB_KIND = re.compile("webview", re.I)
PICTURE_KIND = re.compile("image|video|surface|texture", re.I)  # 本来就没有字的：图片、视频画面
FREE_PARTS = 60      # 算露出来的部分时最多留这么多块（大的优先）

Box = tuple[float, float, float, float]  # 左、上、右、下


_MARKUP = re.compile(r"</?(?:font|b|i|u|em|strong|span|a|big|small|img)\b[^<>]*>", re.I)
_BREAK = re.compile(r"</?(?:br|p|div)\b[^<>]*>", re.I)
_ADDRESS = re.compile(r"(?:https?:)?//\S+|data:\S+", re.I)
_UNSEEN = re.compile("[\u200b-\u200f\u2060\ufeff\u202a-\u202e]")  # 零宽字符：看不见，却让同样的字对不上


def clean(text: str) -> str:
    """应用报的名字里混着的排版标记（<font …>）和看不见的字符去掉，空白并成一个。"""
    if "<" in text:
        text = html.unescape(_MARKUP.sub("", _BREAK.sub(" ", text)))
    return " ".join(_UNSEEN.sub("", text).split())


@dataclass
class Node:
    kind: str       # 控件类名（Button、EditText……）
    text: str
    description: str
    hint: str
    box: Box
    flags: int
    children: list[Node] = field(default_factory=list)
    order: int = 0  # 在同一个父控件里第几个画（系统报的；和 children 的先后不一定一样），大的盖着小的
    res_id: str = ""  # 资源名（包名:id/comment_text），应用没写就是空的

    def has(self, flag: int) -> bool:
        return bool(self.flags & flag)

    @property
    def label(self) -> str:
        name = clean(self.text or self.description)
        return "" if PICTURE_KIND.search(self.kind) and _ADDRESS.fullmatch(name) else name  # 图没写说明，网页拿网址当名字

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def visible(self, view: Box):
        """按画的先后（后面的盖着前面的）给出每个控件和它露在 view 里的框；滚动区域外面的裁掉。"""
        box = _clip(self.box, view)
        if box[2] > box[0] and box[3] > box[1]:
            yield self, box
        if self.has(SCROLLABLE):
            view = box
        for c in sorted(self.children, key=lambda n: n.order):
            yield from c.visible(view)


@dataclass
class Window:
    type: int
    layer: int
    package: str
    box: Box
    root: Node


@dataclass(frozen=True)
class Item:
    """画面上的一项：能操作的控件，或一段字。label 空 = 没写名字的图标。"""
    label: str
    box: Box
    flags: int = 0
    kind: str = ""
    covered: bool = False  # 整个被后画的控件压住，没有露出来能点的地方
    tap: Box | None = None  # 点哪一块：里面的图标或字；正中间被别的控件盖住时是露出来的最大一块。None = 整个控件


def parse(data: dict) -> list[Window]:
    """服务的回复 → 窗口，最上面的排前面。"""
    out = []
    for w in data.get("windows") or []:
        nodes: list[Node] = []
        for parent, kind, text, description, hint, res_id, box, flags, *order in w["nodes"]:
            node = Node(kind, text, description, hint, tuple(box), flags, order=order[0] if order else 0, res_id=res_id or "")
            if 0 <= parent < len(nodes):
                nodes[parent].children.append(node)
            nodes.append(node)
        if nodes:
            out.append(Window(w["type"], w["layer"], w["package"], tuple(w["box"]), nodes[0]))
    return sorted(out, key=lambda w: -w.layer)


def is_bar(w: Window, size: tuple[int, int]) -> bool:
    """状态栏、导航条（横屏时导航条可能竖在一边）。"""
    return w.type == SYSTEM and (w.box[3] - w.box[1] < size[1] * BAR_SHARE or w.box[2] - w.box[0] < size[0] * BAR_SHARE)


def center(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def contains(box: Box, x: float, y: float) -> bool:
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _clip(box: Box, by: Box) -> Box:
    return max(by[0], box[0]), max(by[1], box[1]), min(by[2], box[2]), min(by[3], box[3])


def _area(b: Box) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _share(box: Box, size: tuple[int, int]) -> float:
    return _area(box) / (size[0] * size[1])


def free_part(box: Box, covers: list[Box]) -> Box | None:
    """box 去掉 covers 以后剩下的最大一块长方形；剩下的都太小就是 None。"""
    parts = [box]
    for c in covers:
        cut: list[Box] = []
        for p in parts:
            x0, y0, x1, y1 = _clip(p, c)
            if x1 <= x0 or y1 <= y0:
                cut.append(p)
                continue
            cut += [q for q in ((p[0], p[1], p[2], y0), (p[0], y1, p[2], p[3]), (p[0], p[1], x0, p[3]), (x1, p[1], p[2], p[3]))
                    if q[2] - q[0] >= TAP_SIDE and q[3] - q[1] >= TAP_SIDE]
        parts = sorted(set(cut), key=_area, reverse=True)[:FREE_PARTS]
    return parts[0] if parts else None


def _words(node: Node) -> str:
    """这个控件叫什么：自己写的名字，没有就是里面的字（另有按钮的不算）。"""
    if node.label:
        return node.label
    return " ".join(w for c in node.children if not c.has(ACTIONABLE) and (w := _words(c)))


def _purpose(node: Node) -> str:
    """没写名字的按钮是干什么的：看自己的资源名，没有就看里面的（另有按钮的不算）。"""
    return res_names.purpose(node.res_id) or next(
        (p for c in node.children if not c.has(ACTIONABLE) and (p := _purpose(c))), "")


def _same_button(inner: Node, part: Box, name: str, box: Box) -> bool:
    """按钮里面又一层能点的，是不是还是这个按钮：写的字都在它的名字里；没写字的要盖着它正中间、和它一样宽或一样高（包着图标的那层）。"""
    if inner.has(EDITABLE | CHECKABLE):
        return False
    if words := [n.label for n in inner.walk() if n.label]:
        return all(w in name for w in words)
    return contains(part, *center(box)) and (part[2] - part[0] >= SAME_SPAN * (box[2] - box[0])
                                             or part[3] - part[1] >= SAME_SPAN * (box[3] - box[1]))


def _content(node: Node, box: Box) -> Box | None:
    """按钮里看得见的内容（content bounds）：最大的那块图标或字。按钮的框常带一圈空白，落点照框散开会偏到内容旁边。
    里面另有用途的按钮不算，正中间压着这种按钮的内容也不算。没有合适的是 None。"""
    parts: list[Box] = []
    others: list[Box] = []
    name, todo = _words(node), list(node.children)
    while todo:
        n = todo.pop()
        part = _clip(n.box, box)
        if part[2] - part[0] < MIN_SIDE or part[3] - part[1] < MIN_SIDE:
            continue
        if n.has(ACTIONABLE) and not _same_button(n, part, name, box):
            others.append(part)
        elif n.children:
            todo += n.children
        elif n.label or "Image" in n.kind:
            parts.append(part)
    return max((p for p in parts if not any(contains(o, *center(p)) for o in others)), key=_area, default=None)


def _modal(painted: list[tuple[Node, Box]], size: tuple[int, int]) -> Node | None:
    """弹窗的遮罩（scrim）：铺满画面、自己能点（点在哪都被它接住）、没名字，里面只有一小块内容、带着有字的按钮。
    视频上的透明手势层也铺满，但按钮散在四边，不算。"""
    for node, box in reversed(painted):
        if not node.has(CLICKABLE) or node.label or _share(box, size) < SCRIM_SHARE:
            continue
        inside = [n for c in node.children for n in c.walk()]
        shown = [_clip(n.box, box) for n in inside if n.label or n.has(ACTIONABLE)]
        if not any(n.has(ACTIONABLE) and _words(n) for n in inside):
            continue
        around = min(b[0] for b in shown), min(b[1] for b in shown), max(b[2] for b in shown), max(b[3] for b in shown)
        if _area(around) <= DIALOG_SHARE * _area(box):
            return node
    return None


def _tap_spots(w: Window, above: list[Box], size: tuple[int, int]) -> dict[int, Box | None]:
    """控件 → 该点哪一块（键是 id(控件)）：里面的图标或字；那里或正中间被后画的能点的控件、上面的窗口盖住的，点露出来的部分；
    整个被压住的是 None；不在里面的点整个控件。
    铺满大半屏的透明层、控件自己里面的按钮压着它时不算压住：照旧点正中间。"""
    painted = list(w.root.visible((0, 0, *size)))
    out: dict[int, Box | None] = {}
    modal = _modal(painted, size)
    front = {id(n) for n in modal.walk()} if modal is not None else set()
    behind = False  # 走到遮罩下面了
    covers: list[tuple[int, Box]] = [(0, b) for b in above]
    solid = list(covers)
    for node, box in reversed(painted):  # 从最上面的往下：走到谁，covers 里就是盖着它的
        if node is modal:
            behind = True
        if not node.has(ACTIONABLE):
            continue
        if behind and id(node) not in front:
            out[id(node)] = None
            continue
        inside = {id(n) for n in node.walk()}
        content = _content(node, box) if node.has(CLICKABLE) and not node.has(EDITABLE | CHECKABLE) else None
        if content is not None and not any(contains(c, *center(content)) for k, c in covers if k not in inside):
            out[id(node)] = content
        elif any(contains(c, *center(box)) for _, c in covers):
            if (part := free_part(box, [c for _, c in covers])) is not None:
                out[id(node)] = part
            else:
                others = [b for k, b in solid if k not in inside]
                if any(contains(b, *center(box)) for b in others) and free_part(box, others) is None:
                    out[id(node)] = None
        covers.append((id(node), box))
        if _share(box, size) < BACKDROP_SHARE:
            solid.append((id(node), box))
    return out


def _collect(node: Node, size: tuple[int, int], out: list[Item], absorbed: set[int], view: Box,
             taps: dict[int, Box | None]) -> None:
    """view：现在露出来的范围。能滚的区域外面的（网页照样报出来）看不见，不列。taps：见 _tap_spots。"""
    box = _clip(node.box, view)
    if node.has(SCROLLABLE):
        view = box

    def item(label: str) -> Item:
        if not node.has(EDITABLE | CHECKABLE):  # 输入框、开关另有叫法
            label = res_names.named(label, _purpose(node))
        return Item(label[:TEXT_CHARS], box, node.flags, node.kind, covered=taps.get(id(node), box) is None,
                    tap=taps.get(id(node)))

    big_enough = box[2] - box[0] >= MIN_SIDE and box[3] - box[1] >= MIN_SIDE
    if node.has(ACTIONABLE) and big_enough and _share(box, size) < BACKDROP_SHARE:
        label = node.label
        if not label and not node.has(EDITABLE):  # 自己没写名字：用里面的字（读屏也这样念一行）
            parts: list[str] = []
            todo = list(node.children)
            while todo:
                child = todo.pop(0)
                if child.has(ACTIONABLE):  # 里面另有按钮：它自己算一项
                    continue
                said = child.label
                if said and len(" ".join([*parts, said])) <= LABEL_CHARS:
                    absorbed.add(id(child))
                    if said not in parts:
                        parts.append(said)
                todo[:0] = child.children
            label = " ".join(parts)
        inner = any(c.has(ACTIONABLE) for child in node.children for c in child.walk())
        bar = not label and box[3] - box[1] < size[1] * STRIP_SHARE and bool(_purpose(node))  # 整条能点、里面另有小按钮的搜索栏
        if label or node.has(EDITABLE) or not inner or bar:
            out.append(item(label))
    elif node.label and id(node) not in absorbed and big_enough:
        out.append(item(node.label))
    for child in node.children:
        _collect(child, size, out, absorbed, view, taps)


def items(windows: list[Window], size: tuple[int, int]) -> list[Item]:
    """给模型看的各项，从上到下、从左到右。状态栏、导航条、键盘不列；被上面的窗口盖住的不列。"""
    out: list[Item] = []
    covers: list[Box] = []
    bars: list[Box] = []
    for w in windows:
        if w.type == ACCESSIBILITY_OVERLAY:
            continue
        if is_bar(w, size):
            bars.append(w.box)
            continue
        found: list[Item] = []
        if w.type != INPUT_METHOD:
            _collect(w.root, size, found, set(), (0, 0, *size), _tap_spots(w, covers + bars, size))
        out += [i for i in found if not any(contains(c, *center(i.box)) for c in covers)]
        covers.append(w.box)
    return sorted(_named(_distinct(out)), key=lambda i: (round(center(i.box)[1] / 40), i.box[0]))


def blanks(windows: list[Window], size: tuple[int, int]) -> list[Box]:
    """画面上占了一大块、里面却什么都没报出来的地方（内容自己画、没交给系统的网页视图等）：这几块要改用截图认。
    网页视图、只有一个名字的空壳（浏览器的网页是个写着「网页视图」的普通容器）空着就算；没名字的要没有东西压在上面，
    不然只是底板。键盘挡住的部分裁掉。"""
    out: list[Box] = []
    shown = items(windows, size)
    bottom = min((w.box[1] for w in windows if w.type == INPUT_METHOD), default=size[1])
    for w in windows:
        if w.type in (INPUT_METHOD, ACCESSIBILITY_OVERLAY) or is_bar(w, size):
            continue
        for node, box in w.root.visible((0, 0, size[0], bottom)):
            if _share(box, size) < BLANK_SHARE or PICTURE_KIND.search(node.kind):
                continue
            if any(n.label or n.has(ACTIONABLE) for c in node.children for n in c.walk()):
                continue
            over = [i for i in shown if i.box != node.box and contains(box, *center(i.box))]
            shell = WEB_KIND.search(node.kind) or (node.description and not node.text)
            if (shell or not over) and not any(_within(box, b) for b in out):
                out.append(box)
        if _share(w.box, size) > BACKDROP_SHARE:  # 下面的窗口被它盖住了
            break
    return out


def _within(a: Box, b: Box) -> bool:
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def _distinct(found: list[Item]) -> list[Item]:
    """按钮里又单独写了一遍的字（「热点，按钮」里的「热点」）、叠在一起的同名两层，只留外面那个能点的。"""
    buttons = [i for i in found if i.flags & ACTIONABLE and i.label]

    def repeated(i: Item) -> bool:
        return bool(i.label) and not i.flags & (EDITABLE | CHECKABLE) and any(
            b is not i and b.box != i.box and _within(i.box, b.box)
            and (i.label == b.label or (not i.flags & ACTIONABLE and i.label in b.label)) for b in buttons)

    return [i for i in found if not repeated(i)]


def _named(found: list[Item]) -> list[Item]:
    """没写名字的开关用它所在那一行的名字，模型才知道是谁的开关。"""
    out = []
    for i in found:
        if not i.label and i.flags & CHECKABLE:
            rows = [r for r in found if r.label and r is not i and _within(i.box, r.box)]
            row = min(rows, key=lambda r: (r.box[2] - r.box[0]) * (r.box[3] - r.box[1]), default=None)
            i = replace(i, label=f"「{row.label}」的开关" if row else "开关")
        out.append(i)
    return out


def picker_at(windows: list[Window], x: float, y: float, max_height: float) -> Node | None:
    """这一点上的滚轮（NumberPicker、WheelView 这类，或能滚的小块区域）；高过 max_height 的是页面，不算。
    点没落在滚轮里就取同一列、离得最近的那个（一个滚轮的高度以内）。"""
    for w in windows:
        if w.type in (INPUT_METHOD, ACCESSIBILITY_OVERLAY) or not contains(w.box, x, y):
            continue
        wheels = [n for n in w.root.walk() if (n.has(SCROLLABLE) or PICKER_KIND.search(n.kind))
                  and n.box[0] <= x < n.box[2] and 0 < n.box[3] - n.box[1] <= max_height]

        def away(n: Node) -> tuple[float, float]:
            return max(n.box[1] - y, y - n.box[3], 0), n.box[3] - n.box[1]

        best = min(wheels, key=away, default=None)
        return best if best is not None and away(best)[0] <= best.box[3] - best.box[1] else None
    return None


class UiTreeClient:
    """一台设备的读控件服务：第一次用时起，断了下次重连。线程安全。"""

    def __init__(self, adb: Adb) -> None:
        self.adb = adb
        self._sock: socket.socket | None = None
        self._server: subprocess.Popen | None = None
        self._port = 0
        self._failed, self._pause = float("-inf"), RETRY_FIRST
        self._lock = threading.Lock()
        self.caret: Box | None = None  # 刚写完字时光标在哪（设备像素，宽是 0）

    def windows(self) -> list[Window] | None:
        """现在的控件树；服务起不来、设备不给读是 None。"""
        with self._lock:
            if time.monotonic() - self._failed < self._pause:
                return None
            for attempt in (1, 2):
                try:
                    got = self._ask()
                    if "windows" not in got:  # 正好在换页，控件读到一半没了：服务还在，马上再问一次
                        continue
                    self._pause = RETRY_FIRST
                    return parse(got)
                except (OSError, AdbError, ValueError, struct.error, KeyError) as e:
                    self._close()
                    if attempt == 2:
                        if self._failed > float("-inf") and time.monotonic() - self._failed < 2 * self._pause:
                            self._pause = min(self._pause * 2, RETRY_AFTER)
                        self._failed = time.monotonic()
                        print(f"读控件的服务连不上，{self._pause:.0f} 秒后再试，先用截图：{type(e).__name__} {e}", flush=True)
        return None

    def insert(self, text: str) -> bool:
        """写进光标所在的输入框（接着写），不经过剪贴板和输入法。应用不认、没有输入框是 False。"""
        body = text.encode()
        with self._lock:
            self.caret = None
            if time.monotonic() - self._failed < self._pause:
                return False
            try:
                got = self._ask(b"I" + struct.pack(">I", len(body)) + body)
                at = got.get("caret") or []
                self.caret = (at[0], at[1], at[2], at[3]) if len(at) == 4 else None
                return bool(got.get("ok"))
            except (OSError, AdbError, ValueError, struct.error):
                self._close()  # 不重发：下一次读控件时会重连
                return False

    def clear(self, x: float, y: float) -> bool:
        """点的就是正在写的框时把它清空（负数 = 按了全选，不看位置）。不是这个框、本来就空是 False。"""
        return bool(self._try(b"C" + struct.pack(">ii", round(x), round(y))).get("ok"))

    def focused_text(self) -> str | None:
        """正在写的框里现在的字；没有框、是密码框、读不到是 None。"""
        got = self._try(b"F").get("text")
        return got if isinstance(got, str) else None

    def _try(self, request: bytes) -> dict:
        with self._lock:
            if time.monotonic() - self._failed < self._pause:
                return {}
            try:
                return self._ask(request)
            except (OSError, AdbError, ValueError, struct.error):
                self._close()
                return {}

    def _ask(self, request: bytes = b"T") -> dict:
        sock = self._sock or self._connect()
        sock.sendall(request)
        return json.loads(self._take(sock, struct.unpack(">I", self._take(sock, 4))[0]))

    @staticmethod
    def _take(sock: socket.socket, n: int) -> bytes:
        got = bytearray()
        while len(got) < n:
            part = sock.recv(min(65536, n - len(got)))
            if not part:
                raise ConnectionError("读控件的服务断开了")
            got += part
        return bytes(got)

    def _connect(self) -> socket.socket:
        name = f"cw_ui_tree_{random.randrange(1 << 31):08x}"
        self.adb.push(JAR, REMOTE)
        self._port = int(self.adb.run("forward", "tcp:0", f"localabstract:{name}").split()[-1])
        self._server = subprocess.Popen(
            [str(self.adb.exe), *(["-s", self.adb.serial] if self.adb.serial else []), "shell",
             f"CLASSPATH={REMOTE} app_process / {MAIN} {name}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(CONNECT_TRIES):
            time.sleep(CONNECT_GAP)
            sock = socket.create_connection(("127.0.0.1", self._port), timeout=READ_TIMEOUT)
            with contextlib.suppress(OSError):
                if sock.recv(1):  # 服务起来了才回这一个字节；没起来时 adb 接了又马上断
                    self._sock = sock
                    return sock
            sock.close()
        raise ConnectionError("读控件的服务没起来")

    def close(self) -> None:
        with self._lock:
            self._close()

    def _close(self) -> None:
        if self._sock is not None:
            with contextlib.suppress(OSError):
                self._sock.close()  # 连接一断，设备上的服务自己退出
            self._sock = None
        if self._server is not None:
            self._server.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._server.wait(2)
            self._server = None
        if self._port:
            with contextlib.suppress(AdbError):
                self.adb.run("forward", "--remove", f"tcp:{self._port}", check=False)
            self._port = 0


_CLIENTS: dict[str, UiTreeClient] = {}
_LOCK = threading.Lock()


def client(adb: Adb) -> UiTreeClient:
    with _LOCK:
        return _CLIENTS.setdefault(adb.serial, UiTreeClient(adb))


def close(serial: str) -> None:
    """这台还回去了：停掉设备上的服务。"""
    with _LOCK:
        found = _CLIENTS.pop(serial, None)
    if found is not None:
        found.close()


def close_all() -> None:
    for serial in list(_CLIENTS):
        close(serial)
