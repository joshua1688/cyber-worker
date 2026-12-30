"""导出聊天截图：照助手窗口的样子（标题栏、聊天、输入框）把选中的几段画成长图，存进图片库。

画法和页面上是同一套：后台网页打开 chat-shot.html，它拿着这些记录照窗口画，一段一段截下来接成一张长图；
长到手机常打不开的程度才分第二张（chat-shot.js TALL）。
密钥、证件号、银行卡号一律打码，登录二维码不画，不管选没选。
"""
from __future__ import annotations

import copy
import secrets
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from cyber_worker.automation.media import captures, headless
from cyber_worker.engine.chat_pick import IT, YOU, Part
from cyber_worker.engine.privacy import LOCKED, PATTERNS

KIND = "chat_shot"
WAIT = 20              # 一段最多等几秒
PAGES_MAX = 10         # 一次最多分几张
SCALE = 2              # 一个页面像素画几个点：再大，长图的文件太大
AT_ONCE = 3            # 同时截几段
SCRIPT = Path(__file__).with_name("static") / "snap-noop.js"
MASK = "••••••"
# 这些键下面是编号、地址、文件，不是给人看的字：不打码（一长串数字的编号会被当成卡号）
_NOT_WORDS = frozenset({"id", "kind", "image", "url", "href", "src", "path", "pic", "frame", "from", "store", "folder", "icon",
                        "workflow_id", "status", "type", "sticker"})


def masked(text: str) -> str:
    for kind, pattern in PATTERNS:
        if kind in LOCKED:
            text = pattern.sub(lambda m: m[0].replace(m["v"], MASK) if "v" in m.re.groupindex and m["v"] else MASK, text)
    return text


def _clean(x, key: str = ""):
    if isinstance(x, str):
        return x if key in _NOT_WORDS else masked(x)
    if isinstance(x, list):
        return [_clean(v, key) for v in x]
    if isinstance(x, dict):
        return {k: _clean(v, k) for k, v in x.items()}
    return x


def for_picture(entry: dict) -> dict:
    """画进图里的样子：打码，去掉登录二维码和以前导出的截图（图里套图）。"""
    e = _clean(copy.deepcopy(entry))
    if run := e.get("run"):
        run["qr"], run["next"] = None, None
        run["cards"] = [c for c in run.get("cards") or [] if c.get("kind") != KIND]
    return e


def _words(cards: list) -> str:
    """卡片里的字，给挑选的模型看：标题和积木里的字。"""
    out: list[str] = []

    def walk(x) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k not in _NOT_WORDS:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and x.strip():
            out.append(x.strip())
    walk(cards)
    return " ".join(out)


def parts_of(entries: list[dict]) -> list[Part]:
    """一条记录 → 你说的一块、助手答的一块。以前导出的截图、正在做的不算。"""
    out = []
    for e in entries:
        kind, when = e.get("kind"), float(e.get("when") or 0)
        if kind in (KIND, "active"):
            continue
        run = e.get("run") or {}
        said = [run.get("text")] if run else [e.get("you")]
        said += [t.get("shown") or t.get("you") for t in run.get("talk") or []]
        cards = run.get("cards") or []
        if any(c.get("kind") == KIND for c in cards):  # 让截图的那句和它的结果
            continue
        replies = [run.get("note") or run.get("error"), *(t.get("q") for t in run.get("talk") or [])] if run else [
            e.get("text"), (e.get("card") or {}).get("draft"), _words(e.get("changes") or [])]
        words = [("；".join(str(x) for x in said if x), YOU), (" ".join([*(str(x) for x in replies if x), _words(cards)]), IT)]
        out += [Part(f"{e['id']}:{side}", when, masked(text)) for text, side in words if text.strip()]
    return out


class ChatShot:
    """shoot(记录, 选中的块) → 图片库里的几张图。helper：后台网页外壳在哪；persona：标题栏上是谁。"""

    def __init__(self, base_url: Callable[[], str], root: Path, helper: Callable[[], str | None],
                 theme: Callable[[], str], persona: Callable[[], dict | None]) -> None:
        self.base_url, self.root, self.helper, self.theme, self.persona = base_url, Path(root), helper, theme, persona
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()  # 一次导一份

    def job(self, key: str) -> dict | None:
        return self._jobs.get(key)

    def shoot(self, entries: list[dict], keys: list[str]) -> list[str]:
        path = self.helper()
        if not headless.available(path):
            raise ValueError("这台电脑上还画不了聊天截图：用系统自带的截图截这个窗口吧")
        wanted = set(keys)
        rows = [for_picture(e) for e in entries if {f"{e['id']}:{YOU}", f"{e['id']}:{IT}"} & wanted]
        with self._lock:
            key = secrets.token_hex(8)
            self._jobs[key] = {"items": rows, "keys": keys, "persona": self.persona()}
            try:
                first, plan = self._piece(path, key, 0, 0)
                if len(plan) > PAGES_MAX:
                    raise ValueError("选得太多，一次画不下：少选几天，或者去掉一些再导出")
                todo = [(p, n) for p, many in enumerate(plan) for n in range(many) if (p, n) != (0, 0)]
                with ThreadPoolExecutor(AT_ONCE) as pool:
                    got = dict(zip(todo, pool.map(lambda x: self._piece(path, key, *x)[0], todo), strict=True))
            finally:
                self._jobs.pop(key, None)
        got[0, 0] = first
        return [self._save([got[p, n] for n in range(many)]) for p, many in enumerate(plan)]

    def _save(self, pieces: list[np.ndarray]) -> str:
        """几段上下接成一张长图。"""
        width = min(x.shape[1] for x in pieces)
        data = cv2.imencode(".png", np.vstack([x[:, :width] for x in pieces]), [cv2.IMWRITE_PNG_COMPRESSION, 6])[1].tobytes()
        return captures.save(self.root, data, ".png", "capture", where="聊天截图", long=True)

    def _piece(self, path: str | None, key: str, page: int, n: int) -> tuple[np.ndarray, list[int]]:
        """截第 page 张的第 n 段：回（图, 每张各分几段）。"""
        self.root.mkdir(parents=True, exist_ok=True)
        out, plan, done = self.root / f".{key}-{page}-{n}.png", [1], False
        url = f"{self.base_url()}/chat-shot?theme={self.theme()}&page={page}&piece={n}#{key}"
        rows = headless.run(url, SCRIPT, WAIT, path, snap_to=str(out), scale=SCALE)
        try:
            for row in rows:
                if row and row.get("plan"):
                    plan = [int(x) for x in row["plan"]]
                if row and ("snapped" in row or "error" in row):
                    done = "snapped" in row
                    break
            img = cv2.imdecode(np.fromfile(out, np.uint8), cv2.IMREAD_COLOR) if done and out.is_file() else None
            if img is None:
                raise ValueError("图没画出来：再点一次「导出」试试")
            return img, plan
        finally:
            getattr(rows, "close", lambda: None)()
            out.unlink(missing_ok=True)
