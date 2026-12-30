"""画面上的提示靠不靠得住：旧说明、画面和以前一样、题目变了还原样做。"""

from __future__ import annotations

import json
import re

from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools import traits

REREAD = ("画面上的题目 / 要求变了：{changes}。按现在的题目重新判断；之前「记下」的做法、要找的东西是旧题的，作废，"
          "别照旧题再做一遍")


REDO_HELD = ("题目变了，你又原样做了同一个动作（{what}），这一次没执行：按现在的题目决定怎么做；"
             "真要原样再来就再说一次")


_REREAD_ACTS = traits.having(rereads=True)


REREAD_LOCAL = 3   # 一次动作后换了内容的句子不超过这么多条才算「换题」（再多就是整页换了：翻页、打开新页面）


_DIGITS = re.compile(r"\d+")


_SENTENCE = re.compile(r"[\u4e00-\u9fffA-Za-z]{2}")  # 像一句话（有字），不是数字、计时


def _sentence(text: str) -> bool:
    t = text.strip()
    if t.startswith(f"{planner.SPOT_NAME}（"):  # 没名字的图标按位置叫，旁边多一个少一个叫法就变，不是题目
        return False
    return len(t) >= 4 and bool(_SENTENCE.search(t))


class Reread:
    """重新审题（re-read the task）：靠画面变化判断，不靠有没有出错。动手前记下画面上的每段字（编号 → 字），
    动手后同一个控件的字换了（一句话，不是数字、计时、刚打字的输入框），就是题目 / 要求变了：
    下一问先告诉它「原来 → 现在」、旧做法作废；它又原样做同一个动作就拦一次（坚持就放行，不卡死）。
    题目那块没变就照旧做；整页都换了（翻页、开新页面）不算换题。"""

    def __init__(self) -> None:
        self.before: dict[str, str] | None = None  # 动手前画面上的字
        self.last: tuple[str, str] | None = None
        self.stale: tuple[str, str] | None = None
        self.held = False

    @staticmethod
    def sig(d) -> tuple[str, str]:
        return d.tool, json.dumps(d.args or {}, ensure_ascii=False, sort_keys=True, default=str)

    def acted(self, d, seen) -> None:
        if d.tool in _REREAD_ACTS:
            typed = {str((d.args or {}).get(k)) for k in ("ref", "target") if (d.args or {}).get(k)}
            self.before = {r: t for r, t in seen if r not in typed}
            self.last = self.sig(d)
        else:
            self.before = self.last = None

    def review(self, seen) -> str | None:
        """问模型之前：同一个控件上的句子换了内容 → 返回要塞给它的提醒。"""
        before, last, self.before, self.last = self.before, self.last, None, None
        if not before:
            return None
        now = dict(seen)
        changed = [(before[r], now[r]) for r in before if r in now and now[r] != before[r]
                   and _sentence(before[r]) and _sentence(now[r])
                   and _DIGITS.sub("", before[r]) != _DIGITS.sub("", now[r])]  # 只有数字变了（计时、计数）不算
        if not changed or len(changed) > REREAD_LOCAL:
            self.stale = None
            return None
        self.stale, self.held = last, False
        return REREAD.format(changes="；".join(f"原来「{a[:60]}」→ 现在「{b[:60]}」" for a, b in changed))

    def hold(self, d) -> str | None:
        """模型的决定：题目变了还原样再做一遍 → 这一次不执行，返回告诉它的话。"""
        if self.stale is None:
            return None
        if d.tool not in _REREAD_ACTS or self.sig(d) != self.stale or self.held:
            self.stale = None  # 先看了（放大、读字），或者换了做法：放行
            return None
        self.held = True
        return REDO_HELD.format(what=d.tool)


_COUNTER = re.compile(r"已|共|步|次|秒|分钟|计时|得分|分数")


_STATUS = re.compile(r"过期|失败|错误|出错|重试|超时|无效|expired|error|failed|try again|invalid", re.I)


class StaleNotes:
    """吓人的状态说明（已过期、失败、请重试）好几步都没变过，画面别的地方却一直在变：多半是控件说明里留下的旧话
    （系统没更新），不是现在的状态。给模型看时标出来，让它以画面上现在看到的为准，不照着旧话去做。"""

    STEPS = 2  # 连着这么多步原样都在、画面别处变过，才标

    def __init__(self) -> None:
        self.first: dict[str, tuple[int, frozenset]] = {}  # 那句话 → (第一次见是第几步, 那时画面上的其它字)
        self.turn = 0

    def mark(self, seen: tuple) -> tuple:
        self.turn += 1
        texts = frozenset(t for _, t in seen)
        out = []
        for ref, text in seen:
            if not _STATUS.search(text or ""):
                out.append((ref, text))
                continue
            since, then = self.first.setdefault(text, (self.turn, texts))
            if self.turn - since >= self.STEPS and texts != then:
                text = f"{text}（这句说明好几步前就在了，一直没变，画面别处却变过：可能是旧的，以画面上现在看到的为准）"
            out.append((ref, text))
        self.first = {t: v for t, v in self.first.items() if t in texts}  # 不见了的下次再出现重新算
        return tuple(out)


class Revisits:
    """局面绕回来了：同一个画面（步数、计时这类计数不算）这件事里第三次出现，多半是把上一步又撤了回去。
    不分游戏、不分程序：解谜来回推、迷宫在同一格同一朝向转圈、页面来回切都算。
    给了截图时字一样还要样子也一样才算（字不变、图换了新的：点过的格子换图、换了一道题，不是回到老样子）。"""

    AGAIN = 2  # 之前已经见过几次才提醒
    THUMB = (32, 20)  # 比样子时缩到这么大（灰度）
    LOOK_SAME = 6.0  # 缩小后平均差不到这么多（0–255）算样子一样
    NOTE = ("提醒：现在的局面之前已经出现过 {n} 次了，你可能在来回打转（刚才那步很可能把前面的一步撤了回去）。"
            "先把从这里到目标的整条路线想清楚、记下来，再一步步照着做；不要做和上一步正好相反的动作。"
            "这只说明画面和以前一样，不代表做完了：做没做完照题目本身看（比如点过的图换成了新图，新图里可能还有要点的）")

    def __init__(self) -> None:
        self.count: dict[tuple, int] = {}
        self.looks: dict[tuple, list] = {}  # 同样的字时见过的样子（缩略图）

    @staticmethod
    def key(texts, where=None) -> tuple:
        return (tuple(re.sub(r"\d+", "#", t) if _COUNTER.search(t) else t for t in texts), where)

    @classmethod
    def thumb(cls, img):
        import cv2
        import numpy as np
        gray = cv2.cvtColor(np.ascontiguousarray(img[..., :3]), cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, cls.THUMB, interpolation=cv2.INTER_AREA).astype("int16")

    def after(self, texts, where=None, look=None) -> str:
        """这一步看到的画面；该提醒就返回提醒的话。画面空着（还没打开程序）不算。look：这时的截图（没有就只比字）。"""
        if not texts:
            return ""
        k = self.key(texts, where)
        try:
            t = None if look is None else self.thumb(look)
        except (TypeError, ValueError, IndexError, AttributeError):
            t = None  # 截图不像一张图（假的驱动）：只比字
        if t is not None:
            seen = self.looks.setdefault(k, [])
            n = sum(1 for o in seen if o.shape == t.shape and float(abs(o - t).mean()) < self.LOOK_SAME)
            seen.append(t)
            return self.NOTE.format(n=n) if n >= self.AGAIN else ""
        self.count[k] = self.count.get(k, 0) + 1
        n = self.count[k] - 1
        return self.NOTE.format(n=n) if n >= self.AGAIN else ""
