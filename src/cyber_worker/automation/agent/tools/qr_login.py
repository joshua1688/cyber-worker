"""扫码登录：把登录页上的二维码截下来给你扫（助手窗口里、聊天软件里），等你回答的时候一直盯着那一页。

- 登录框先给的是账号密码、码要点一下才出来：写着扫码登录的先点，没用就问模型角上的二维码小图标在哪，点它；
- 码换了（过期后网站自己换、我们点了刷新）：截新的，页面和聊天软件里跟着换；
- 页面上（或码上盖着）写着过期 / 失效：先点写着刷新的控件，没有就点码，最多 REFRESH_MAX 次；
- 写着「扫描成功 / 请在手机上确认」：标成扫好了，等你在手机上点确认；
- 拿不准（码读不出、字认不出是什么意思、画面上有好几个码）：问看图模型一次（engine/qr_judge），
  哪个是登录码、现在什么状态、该点哪儿换码；最多问 JUDGE_MAX 次；
- 码不见了一阵、也没写过期：多半登录进去了，当成你回答了「扫码登录好了」，让模型看画面确认。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import numpy as np

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.shot_cue import ShotCue
from cyber_worker.automation.agent.tools.candidates import marked
from cyber_worker.automation.agent.tools.screenshot import png
from cyber_worker.automation.media import captures
from cyber_worker.automation.vision import qr

TICK = 1.5          # 等回答时隔多久看一眼登录页
GONE_TICKS = 3      # 码连着这么多次都不见了（又没写过期）才算登录进去了，页面加载的一下不算（看到过「扫描成功」的，一次就算）
OPEN_WAIT = 1.5     # 点了扫码入口等码出来
REFRESH_MAX = 3     # 过期了最多帮你点几次刷新
REFRESH_WAIT = 1.0  # 点了刷新等新码出来
REFRESH_LOOK = 3.0  # 点了刷新隔多久再看换没换
JUDGE_MAX = 6       # 一次扫码最多问几次看图模型
NEAR = 0.5          # 和上次的码重叠这么多（IoU）就当还是那个位置的码
EXPIRED = re.compile(r"过期|已失效|二维码失效|刷新二维码|点击刷新|重新获取|expired", re.I)
SCAN_HINT = re.compile(r"扫码|扫一扫|二维码|小程序码|scan", re.I)  # 画面上写着要扫码：码多半就在
ENTRY = re.compile(r"(?:扫码|二维码|扫一扫).{0,4}登[录陆]")  # 点它才出码的入口
ENTRY_MAX = 20      # 入口的字不会很长：长的是说明
ASK_ENTRY = "登录框角上的二维码小图标（点它会换成扫码登录；不是关闭的叉）"
ASK_WHERE = "登录用的二维码或微信小程序码（手机扫的那个方块或圆形的码）"
REFRESH = re.compile(r"刷新|重新获取|重新生成|refresh|reload", re.I)  # 能点来换码的控件
SCANNED = re.compile(r"扫描成功|扫码成功|已扫码|已扫描|在手机上(点击)?确认|请在手机上|scanned", re.I)
# 码收走了、还在等手机上点确认（微信写「需在手机上完成登录」）。只在码不见时看：没扫时的说明里也常有「在手机上…登录」
CONFIRMING = re.compile(r"在手机上.{0,6}(确认|登录|完成|允许)|等待.{0,4}确认|confirm.{0,20}phone", re.I)
DONE_REPLY = "扫码登录好了（登录页上的二维码不见了：先看一眼画面，确认真的登录上了再接着做）"
DONE_SHOWN = "✓ 扫码登录好了"
NOT_FOUND = ("画面上没认出二维码（qr: true 只在登录页上看得到二维码时写）；"
             "要登录但不能扫码就去掉 qr，用 secrets / takeover 问用户")
NO_PAGE = ("要登录的那一页现在没开着，没有二维码可以给用户扫：先用 open 打开要登录的那个网站（或 App）、停在它的登录页，"
           "再 ask_user 带 qr: true 问一次，不要先关掉")


class QrLogin:
    """一次扫码登录：start 截码，tick 在等回答时反复调。"""

    def __init__(self, rt, run, driver) -> None:
        self.rt, self.run, self.driver = rt, run, driver
        self.root = Path(rt.capture_dir or "user_data/captures")
        self.judge = getattr(rt, "qr_judge", None)  # (标好号的截图, 几个码) → qr_judge.Verdict | None
        self.box: tuple[int, int, int, int] | None = None
        self.last: np.ndarray | None = None
        self.path = ""          # 现在这张码的本机路径（聊天软件发图用）
        self.missing = 0
        self.refreshed = 0
        self.asked = 0
        self.spot: tuple[float, float, float, float] | None = None  # 模型说的换码该点的框（0–1）
        self.gone = False  # 登录页的窗口已经不在了
        self.scanned_told = False
        self.next = 0.0
        self.cue = ShotCue(run, rt._op, driver)

    def start(self) -> bool:
        """截下画面上的登录二维码；没找到、窗口已经关了回 False（gone 说是不是窗口没了）。"""
        try:
            return self._start()
        except LiveError:
            self.gone = True
            return False

    def _start(self) -> bool:
        if self.driver is None:
            self.gone = True
            return False
        img = self.driver.capture()
        if not qr.find_all(img) and self._open_code(img):
            img = self.driver.capture()
        box, verdict = self._pick(img)
        if box is None:
            return False
        state = self._read(self._texts() + " " + self._covered(_crop(img, box)))
        if state is None and not qr.readable(_crop(img, box)):
            state = self._ask(img, box, verdict)
        if state == "expired":  # 截到的码已经过期：先点刷新再截
            self.box = box
            self._refresh()
            time.sleep(REFRESH_WAIT)
            img = self.driver.capture()
            box = self._pick(img)[0] or box
        self._keep(img, box)
        time.sleep(self.cue.pressing())  # 先看到框住、听到快门，码再放到问题下面
        self.next = time.monotonic() + TICK
        return True

    def _open_code(self, img: np.ndarray) -> bool:
        """码还没出来、画面上有扫码登录的入口：先点那行字；只是句提示、点了没反应的，再点模型指的小图标。"""
        entry = next((ref for ref, text in self._controls() if len(text) <= ENTRY_MAX and ENTRY.search(text)), None)
        if entry is None:
            return False
        if hasattr(self.driver, "click"):
            self.driver.click(entry)
            if self._code_shown():
                return True
        locate = getattr(self.rt, "locate", None)
        if locate is None:
            return False
        try:
            icon = locate(png(img), ASK_ENTRY)
        except Exception:  # noqa: BLE001 - 问不到就当没有
            return False
        if icon is None:
            return False
        self._click_part(icon)
        return self._code_shown()

    def _code_shown(self) -> bool:
        time.sleep(OPEN_WAIT)
        return bool(qr.find_all(self.driver.capture()))

    def _pick(self, img: np.ndarray):
        """画面上的登录码：一个就是它；跟着上次的位置；好几个又不知道是哪个就问模型。回 (框, 问到的结论)。"""
        boxes = qr.find_all(img)
        if not boxes:  # 开头才问模型码在哪；已经截到过的，等的时候只看原来那块：扫完码本来就会不见，问一次要卡几十秒
            boxes = self._ask_where(img) if self.box is None else self._still_there(img)
        if not boxes:
            return None, None
        if self.box is not None:
            near = max(boxes, key=lambda b: _iou(b, self.box))
            if _iou(near, self.box) >= NEAR:
                return near, None
        if len(boxes) == 1:
            return boxes[0], None
        verdict = self._judge(img, boxes)
        if verdict is not None and verdict.login is not None:
            return boxes[verdict.login - 1], verdict
        return boxes[0], verdict

    def _still_there(self, img: np.ndarray) -> list:
        """程序认不出、当初靠模型找到的那种码（微信小程序码）：原来那块还是码的样子就还在。"""
        if self.box is None or self.last is None:
            return []
        part = _crop(img, self.box)
        return [self.box] if part.size and (qr.same(self.last, part) or qr.looks_like_code(part)) else []

    def _ask_where(self, img: np.ndarray) -> list:
        """程序按定位图形一个码都没认出，可画面上写着「扫码」这类字：截图问模型码在哪，
        框回来的地方再按码的样子核一遍（像码才用，不像就当没有）。"""
        locate = getattr(self.rt, "locate", None)
        if locate is None or self.asked >= JUDGE_MAX or not SCAN_HINT.search(self._texts()):
            return []
        self.asked += 1
        try:
            box = locate(png(img), ASK_WHERE)
        except Exception:  # noqa: BLE001 - 问不到就当没有
            return []
        if box is None:
            return []
        h, w = img.shape[:2]
        x0, y0, x1, y1 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
        side = max(x1 - x0, y1 - y0)
        x0, y0 = max(0, x0 - side // 4), max(0, y0 - side // 4)  # 模型的框常偏一点：放宽了再按定位图形找
        x1, y1 = min(w, x1 + side // 4), min(h, y1 + side // 4)
        inside = qr.find_all(img[y0:y1, x0:x1])
        if inside:
            return [(a + x0, b + y0, c + x0, d + y0) for a, b, c, d in inside]
        return [(x0, y0, x1, y1)] if qr.looks_like_code(img[y0:y1, x0:x1]) else []

    def _judge(self, img: np.ndarray, boxes: list):
        if self.judge is None or self.asked >= JUDGE_MAX:
            return None
        self.asked += 1
        try:
            return self.judge(marked(img, boxes), len(boxes))
        except Exception:  # noqa: BLE001 - 问不到就按程序自己的判断
            return None

    def _ask(self, img: np.ndarray, box, verdict=None) -> str | None:
        """字认不出、码又读不出：问模型这张码现在什么状态，过期的话记下该点哪儿。"""
        verdict = verdict or self._judge(img, [box])
        if verdict is None or verdict.state is None:
            return None
        self.spot = verdict.refresh
        return {"过期": "expired", "已扫": "scanned", "正常": "ok"}[verdict.state]

    @staticmethod
    def _read(texts: str) -> str | None:
        if SCANNED.search(texts):
            return "scanned"
        if EXPIRED.search(texts):
            return "expired"
        return None

    def _keep(self, img: np.ndarray, box: tuple[int, int, int, int]) -> None:
        x0, y0, x1, y1 = box
        part = img[y0:y1, x0:x1]
        H, W = img.shape[:2]
        rel = captures.save(self.root, png(part), ".png", "capture", where="登录二维码",
                            origin=png(img), box=[x0 / W, y0 / H, (x1 - x0) / W, (y1 - y0) / H])
        self.box, self.last, self.path, self.spot = box, part, str(self.root / rel), None
        self.cue.shutter((x0 / W, y0 / H, x1 / W, y1 / H))
        n = (self.run.qr or {}).get("n", 0) + 1
        with self.rt._lock:
            self.run.qr = {"pic": f"/api/images/file/{rel}", "state": "show", "n": n}
            self.rt.version += 1

    def _texts(self) -> str:
        return " ".join(t for _, t in self._controls())

    def _covered(self, part: np.ndarray) -> str:
        """码上盖着的字（过期的码上常盖一层「已过期，点击刷新」，这行字不一定在控件里）。码读得出就是好码，不用认字。"""
        if part.size == 0 or qr.readable(part):
            return ""
        ocr = getattr(self.rt, "ocr_engine", None)
        if ocr is None:
            return ""
        try:
            return " ".join(b.text for b in ocr.read(part))
        except Exception:  # noqa: BLE001 - 认不了字就只看码
            return ""

    def _scanned(self) -> None:
        self._state("scanned")
        if not self.scanned_told:
            self.scanned_told = True
            self.rt._emit("qr", run_id=self.run.id, state="scanned")

    def _state(self, state: str) -> None:
        if self.run.qr and self.run.qr.get("state") != state:
            with self.rt._lock:
                self.run.qr = {**self.run.qr, "state": state}
                self.rt.version += 1

    def _refresh(self) -> None:
        """过期了换一张：模型指了地方就点那儿；否则先点写着刷新的控件，没有就点码本身。
        上一下点了码没变，下次换另一个地方。"""
        self.refreshed += 1
        if self.spot is not None:
            self._click_part(self.spot)
            self.spot = None
            return
        spots: list[str | None] = [ref for ref, text in self._controls() if REFRESH.search(text)]
        spots.append(None)  # None = 点码的中间（很多网站的「点击刷新」就盖在码上）
        spot = spots[min(self.refreshed - 1, len(spots) - 1)]
        if spot is not None and hasattr(self.driver, "click"):
            self.driver.click(spot)
            return
        if self.box is None:
            return
        geo = self.driver.geometry()
        scale = geo.scale or 1.0
        W, H = geo.width * scale, geo.height * scale
        self._click_part(((self.box[0]) / W, self.box[1] / H, self.box[2] / W, self.box[3] / H))

    def _click_part(self, part: tuple[float, float, float, float]) -> None:
        """点截图上一块的中间（0–1 比例）：换成屏幕上的点。"""
        if not hasattr(self.driver, "click_at"):
            return
        geo = self.driver.geometry()
        self.driver.click_at(geo.x + (part[0] + part[2]) / 2 * geo.width, geo.y + (part[1] + part[3]) / 2 * geo.height)

    def _controls(self) -> list[tuple[str, str]]:
        try:
            return list(self.driver.elements())
        except Exception:  # noqa: BLE001
            return []

    def tick(self) -> str | None:
        """看一眼登录页；登录进去了回要交给模型的回答，否则 None。"""
        if time.monotonic() < self.next:
            return None
        self.next = time.monotonic() + TICK
        try:
            img = self.driver.capture()
        except Exception:  # noqa: BLE001 - 这一下截不到，下回再看
            return None
        box, verdict = self._pick(img)
        at = box or self.box  # 码被盖得认不出时，看原来那块
        changed = at is not None and (box is None or self.last is None or not qr.same(self.last, _crop(img, at)))
        covered = self._covered(_crop(img, at)) if changed else ""  # 码变了 / 不见了：先看上面盖没盖字
        state = self._read(self._texts() + " " + covered)
        if state is None and changed and box is not None and not qr.readable(_crop(img, box)):
            state = self._ask(img, box, verdict)  # 码读不出、字也认不出意思：问模型
        if box is None and state is None and CONFIRMING.search(self._texts() + " " + covered):
            state = "scanned"
        if state == "scanned":
            self.missing = 0
            self._scanned()
            return None
        if state == "expired":
            self.missing = 0
            if self.refreshed < REFRESH_MAX:
                self._refresh()
                self.next = time.monotonic() + REFRESH_LOOK  # 等页面换好再看：还是过期就换个地方再点
            return None
        if box is not None:
            self.missing = 0
            if changed and (not covered.strip() or state == "ok"):
                self._keep(img, box)  # 换了一张新码（盖着字的那种不算，模型看了说能扫的算）
                self.rt._emit("qr", run_id=self.run.id, image=self.path, state="new")
            return None
        self.missing += 1
        return DONE_REPLY if self.missing >= (1 if self.scanned_told else GONE_TICKS) else None


def _crop(img: np.ndarray, box) -> np.ndarray:
    return img[box[1]:box[3], box[0]:box[2]]


def _iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0
