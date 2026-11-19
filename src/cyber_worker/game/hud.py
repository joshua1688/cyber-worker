"""HUD 解析（game-state extraction）：把画面上的分数、命、关卡、倒计时、剩几张这类数字变成程序能直接用的值。

通用，不认是哪个游戏：
1. 开局在画面上（游戏区以外）找一次「字 + 数字」的地方（得分 7、Lives: 3、第 2 关……），记下每一行的位置。
2. 之后每一帧只比这几行的像素：没变就不认；变了才只认这一行（只做识别，不再找字），几十毫秒。
3. 合理性检查：分数这类只会涨的数，一局里变小或一下子跳太多就先不信，连着读到两次一样才算。
读到的值有变化就记成事件（Reading.events），跟踪器 / 控制器直接拿去用，不用问模型。
"""
import re
import time
from dataclasses import dataclass, field

import numpy as np

# 常见的名目 → 统一的名字。只认这些，认不出的名目也保留原字（kind=None）。
KINDS = {
    "score": ("得分", "分数", "积分", "分", "score", "pts", "points"),
    "best": ("最高", "最佳", "纪录", "best", "high", "hi"),
    "lives": ("命", "生命", "剩命", "lives", "life", "hp", "血"),
    "level": ("关", "关卡", "等级", "level", "lv", "stage", "round", "局"),
    "time": ("时间", "倒计时", "毫秒", "秒", "time", "timer", "ms"),
    "left": ("剩", "剩余", "余", "left", "remain"),
    "moves": ("步", "步数", "moves", "steps"),
}
# 只涨不跌（一局之内）的数
MONOTONE = {"score", "best", "moves"}
MAX_JUMP = {"score": 1000}           # 一帧里分数最多涨多少还算正常；超过要连读两次确认
CHANGED = 6                          # 一行里有这么多像素变了才重新认
DIFF = 24                            # 像素颜色差多少算变了


def kind_of(label):
    low = label.lower()
    best = None
    for k, words in KINDS.items():
        for w in words:
            if w in low and (best is None or len(w) > best[1]):   # 最长的名目优先：「最高」不当「分」
                best = (k, len(w))
    return best[0] if best else None


UNITS = ("毫秒", "ms", "秒", "s", "分钟", "min", "%", "张", "个", "条", "次", "颗", "点")
BREAK = re.compile(r"[,，。！!、/|()（）\[\]]")     # 断开：数字前紧挨着它就没有名目
COLON = ":："


def parse(text):
    """「得分 7 最高 43 第 2 局 每步 150 毫秒」→ [("得分","score",7), ("最高","best",43), ("第局","level",2), ("每步","moves",150)]。
    按「字 / 数字」交替切开：数字的名目是它前面那段字；「第 N 局」这种名目夹在两边的，后面那个字归它。"""
    parts = re.split(r"(\d+)", re.sub(r"\s+", "", text))
    out, carry = [], 0                   # carry：前一个数字从这段字开头拿走了几个字
    for i in range(1, len(parts), 2):
        before, after = parts[i - 1][carry:], parts[i + 1] if i + 1 < len(parts) else ""
        before = BREAK.split(before)[-1].strip(COLON).rstrip("xX×*")
        carry = 0
        if before.endswith("第") and after:
            label = before[-1] + after[0]
            carry = 1
            k = kind_of(after[0])
        else:
            label = before
            k = kind_of(before)
            unit = next((u for u in UNITS if after.startswith(u)), None)
            if unit:
                carry = len(unit)
                if kind_of(unit) == "time" or not k:      # 带时间单位的就是时间（「每步 150 毫秒」不是步数）
                    k = kind_of(unit) or k
        if not label and not k:
            continue
        out.append((label, k, int(parts[i])))
    return out


@dataclass
class Line:
    box: tuple                       # 在整窗画面里的 x0, y0, x1, y1
    text: str = ""
    pix: np.ndarray = None           # 上次认的时候这一块的样子


@dataclass
class Reading:
    values: dict = field(default_factory=dict)      # kind 或原名目 → 数
    events: list = field(default_factory=list)      # (kind, 旧值, 新值, 时间)
    ms: float = 0.0                                  # 这次花了多久


FAILS = 3              # 一行连着这么多次认不出数字（被菜单 / 弹窗盖住、界面换了）：重新找一遍
ROLE_AFTER = 1.0       # 程序事件（吃到 / 死了）之后多久内的数字变化算它引起的
ROLE_VOTES = 3         # 同一种对应出现这么多次，才认定一个没名目的数是什么


class HudReader:
    """真实游戏的界面会变：数字挪位置、名目是图标或者干脆没有、菜单弹窗会盖住、换一屏字体颜色都变。
    所以不认死位置：认不出就重新找；读到的数要合理、要连读确认；没名目的数看它怎么变来认（吃到就涨的是分数……）。"""

    def __init__(self, ocr, skip_box=None):
        self.ocr = ocr
        self.skip = skip_box             # 游戏区：不在里面找字
        self.lines = []
        self.values = {}
        self._pending = {}               # 不太信的新值：等第二次读到一样才收
        self._resettable = set()         # 新一局开始后，这些只涨的数允许回到小值一次
        self._recent = []                # 最近的程序事件 (名字, 时间)
        self.votes = {}                  # (数的名字, 事件) → 次数
        self.roles = {}                  # 没名目的数 → 认出来的角色
        self.reads = self.relocates = 0
        self.need_locate = False

    def locate(self, rgb):
        """找一遍：画面上（游戏区以外）哪几行字里有「名目 + 数字」。开局一次，之后只在认不出时再来。"""
        self.lines = []
        for t in self.ocr.read(rgb):
            if not re.search(r"\d", t.text):
                continue
            pad = int(t.h * 2)           # 右边多留两个字宽：分数变成三位数也还在框里
            box = (int(t.x) - 4, int(t.y) - 3, int(t.x + t.w) + pad, int(t.y + t.h) + 3)
            got = parse(t.text)
            if not got:
                continue
            if self.skip and _inside(box, self.skip) and not any(k for _, k, _ in got):
                continue                 # 游戏区里光秃秃的数（飘出来的 +1）不是 HUD；带「得分」这类名目的照认：游戏区常常框大了一圈
            self.lines.append(Line(box=box, text=t.text, pix=_crop(rgb, box).astype(np.int16)))
        r = Reading()
        for ln in self.lines:
            self._take(ln.text, r, trust=not self.values)
        self.need_locate = False
        self.relocates += 1
        r.values = dict(self.values)
        return r

    def new_episode(self):
        """新的一局：只涨不跌的数可以回到小值一次。上一局读到的字作废，等重新读到再用：
        不然重开后的第一帧还拿着上一局的「输了！按 R 重来」，新的一局马上就被判成输了。"""
        for ln in self.lines:
            ln.text, ln.pix = "", None
        self._pending = {}
        self._resettable = set(MONOTONE) | {k for k, v in self.roles.items() if v in MONOTONE}

    def note(self, event):
        """程序自己知道的事（"reward" 吃到 / "death" 死了）：用来认没名目的数，也用来对照读数。"""
        self._recent = [(e, t) for e, t in self._recent if time.monotonic() - t < ROLE_AFTER] + [(event, time.monotonic())]

    def update(self, rgb):
        """每帧调用：只有变了的行才认；认不出的行多了就重新找。"""
        t0 = time.perf_counter()
        if self.need_locate or not self.lines:
            r = self.locate(rgb)
            r.ms = (time.perf_counter() - t0) * 1000
            return r
        r = Reading()
        for ln in self.lines:
            cur = _crop(rgb, ln.box)
            if ln.pix is not None and cur.shape == ln.pix.shape:
                if (np.abs(cur.astype(np.int16) - ln.pix).max(2) > DIFF).sum() < CHANGED:
                    continue
            ln.pix = cur.astype(np.int16)
            txt = self.ocr.read_line(cur)
            self.reads += 1
            if txt and parse(txt):
                ln.text, ln.fails = txt, 0
                self._take(txt, r, trust=False)
            else:
                ln.fails = getattr(ln, "fails", 0) + 1
                if ln.fails >= FAILS:
                    self.need_locate = True     # 被盖住或者界面换了：下次整个重新找
        self._learn_roles(r.events)
        r.values = dict(self.values)
        r.ms = (time.perf_counter() - t0) * 1000
        return r

    def get(self, kind, default=None):
        """按名目拿；没有名目的数，用它表现出来的角色拿。"""
        if kind in self.values:
            return self.values[kind]
        for key, role in self.roles.items():
            if role == kind and key in self.values:
                return self.values[key]
        return default

    def _learn_roles(self, events):
        now = time.monotonic()
        happened = {e for e, t in self._recent if now - t < ROLE_AFTER}
        for key, old, new, _ in events:
            if kind_of(str(key)) or key in KINDS:
                continue                          # 有名目的不用猜
            for e in happened:
                d = "up" if new > old else "down"
                v = self.votes[(key, e, d)] = self.votes.get((key, e, d), 0) + 1
                if v >= ROLE_VOTES:
                    role = {("reward", "up"): "score", ("death", "down"): "lives"}.get((e, d))
                    if role:
                        self.roles[key] = role

    def _take(self, text, r, trust):
        for label, k, num in parse(text):
            key = k or label
            old = self.values.get(key)
            if old == num:
                self._pending.pop(key, None)
                continue
            if not trust and old is not None and not self._plausible(key, old, num):
                if self._pending.get(key) != num:
                    self._pending[key] = num       # 先记着，下次再读到一样才信
                    continue
            self._pending.pop(key, None)
            if old is not None and num < old:
                self._resettable.discard(key)      # 用掉了这一局的「回到小值」
            self.values[key] = num
            if old is not None:
                r.events.append((key, old, num, time.monotonic()))

    def _plausible(self, key, old, new):
        role = key if key in KINDS else self.roles.get(key)
        if role in MONOTONE and new < old and not (key in self._resettable and new <= 1):
            return False
        jump = MAX_JUMP.get(role)
        return not (jump and new - old > jump)


def _crop(rgb, box):
    x0, y0, x1, y1 = box
    h, w = rgb.shape[:2]
    return rgb[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]


def _inside(a, b):
    cx, cy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] <= cx <= b[2] and b[1] <= cy <= b[3]
