"""模型请求的自适应并发（adaptive concurrency limiting，AIMD）：几个帮手同时问同一个模型服务时，
一次放几个进去由实测决定，不写死。

- 上限 cap：服务自己报的能同时处理几个（llama.cpp 的 /props total_slots，第一次问成功以后在后台问一次：
  机器关着时不多等）；不报的（云端、vLLM 这类）用 DEFAULT_CAP。
- 起步就放到 cap。每问完一个，按出字速度（每秒几个 token）调：
  单独一个在算时的速度是基准；几个一起算、单个的速度掉到基准的 SLOW 以下 → 少放一个（乘性减）；
  放满了、速度还在基准的 OK 以上，连着 GROW_AFTER 次 → 多放一个（加性增），最多到 cap。
- 小请求（不想、提示词短：总管判断交给谁、闲聊快路）不排队，免得你说一句话要等别人的大问题算完。
- 超时从轮到它开始算：排队等的时间不算「想太久」（调用方在拿到名额以后才开始计时）。
"""
from __future__ import annotations

import json
import threading
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

DEFAULT_CAP = 16    # 服务不报能同时处理几个：先当成能同时处理很多，变慢了再往下调
SLOW = 0.5          # 单个请求的出字速度掉到单独算时的这么多以下：放多了
OK = 0.75           # 放满了速度还在这么多以上：可以再试着多放一个
GROW_AFTER = 4      # 连着这么多次又满又快才多放一个（慢慢加，免得来回抖）
SMALL_CHARS = 12000  # 不想、提示词不到这么多字：小请求，不排队
MIN_OUT = 20        # 出的字太少（几个 token）算不准速度，不拿来调


class Gate:
    def __init__(self, cap: int = DEFAULT_CAP):
        self.cap = max(1, cap)
        self.limit = self.cap
        self.active = 0
        self.base = 0.0  # 单独一个在算时的出字速度（滑动平均）
        self._good = 0
        self._cond = threading.Condition()
        self.probed = False  # 问过服务能同时处理几个没有
        self.slots = 0  # llama.cpp 报的槽位数（/props total_slots）；0 = 不是 llama.cpp 或还没问到

    def set_cap(self, cap: int) -> None:
        """服务报了能同时处理几个：上限照它定（问不到的 0 不管）。"""
        if cap <= 0:
            return
        with self._cond:
            self.cap = self.slots = cap
            self.limit = min(self.limit, cap)
            self._cond.notify_all()

    @contextmanager
    def slot(self, small: bool = False) -> Iterator[int]:
        """拿一个名额（满了就等）；给出拿到时一共几个在算（包括自己）。小请求不占名额，给出 0。"""
        if small:
            yield 0
            return
        with self._cond:
            while self.active >= self.limit:
                self._cond.wait()
            self.active += 1
            together = self.active
        try:
            yield together
        finally:
            with self._cond:
                self.active -= 1
                self._cond.notify_all()

    def report(self, speed: float, together: int) -> None:
        """一个请求算完：speed = 出字速度（token / 秒），together = 它开始时一共几个在算。"""
        if speed <= 0 or together <= 0:
            return
        with self._cond:
            if together == 1:
                self.base = speed if not self.base else 0.8 * self.base + 0.2 * speed
            if not self.base:
                return
            if together > 1 and speed < self.base * SLOW:
                self.limit = max(1, min(self.limit, together - 1))
                self._good = 0
            elif together >= self.limit and speed >= self.base * OK and self.limit < self.cap:
                self._good += 1
                if self._good >= GROW_AFTER:
                    self.limit += 1
                    self._good = 0
            self._cond.notify_all()


_gates: dict[str, Gate] = {}
_lock = threading.Lock()


def gate_for(base_url: str) -> Gate:
    """同一个模型服务（地址）共用一个闸门：工作室里所有用它的地方（帮手、总管、总结……）一起算。"""
    key = base_url.rstrip("/")
    with _lock:
        if key not in _gates:
            _gates[key] = Gate()
        return _gates[key]


def probe(gate: Gate, base_url: str) -> None:
    """第一次问成功以后，在后台问一次服务能同时处理几个（只问一次）。"""
    if gate.probed:
        return
    gate.probed = True
    threading.Thread(target=lambda: gate.set_cap(slots(base_url)), daemon=True, name="llm-slots").start()


def slots(base_url: str) -> int:
    """服务自己报的能同时处理几个请求：llama.cpp 的 /props 里 total_slots；问不到返回 0。"""
    root = base_url.rstrip("/").removesuffix("/v1")
    try:
        with urllib.request.urlopen(f"{root}/props", timeout=3) as resp:
            return int(json.load(resp).get("total_slots") or 0)
    except (OSError, ValueError, TypeError):
        return 0


PIN_FROM = 4  # 槽位至少这么多才分：最后一个给小请求，倒数第二个给其余不带工具的，前面的留给规划


@contextmanager
def pinned(body: dict, gate: Gate) -> Iterator[dict]:
    """llama.cpp 槽位满了按「最久没用」腾：闲聊短路、判断办没办成、记忆提取这几次小提问会把规划的槽位挤掉，
    两万字前缀全要重读（一次 15–40 秒）。不带工具的请求指定槽位（id_slot）：小请求最后一个、其余倒数第二个。
    规划（带工具）不指定：指定了服务就不去存着的缓存里找前缀（实测连着几件事的第一次规划全部 cached 0）。
    只对 llama.cpp 加：别的服务不认这个字段。"""
    n = gate.slots
    if n < PIN_FROM or body.get("tools"):
        yield body
        return
    yield {**body, "id_slot": n - 1 if small(body) else n - 2}


def small(body: dict) -> bool:
    """不想、提示词短：总管判断、闲聊快路这类几秒的小请求。"""
    thinking = (body.get("chat_template_kwargs") or {}).get("enable_thinking", True)
    return not thinking and len(json.dumps(body.get("messages") or [], ensure_ascii=False)) < SMALL_CHARS
