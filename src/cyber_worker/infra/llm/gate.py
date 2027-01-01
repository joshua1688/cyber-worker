"""模型请求的自适应并发（adaptive concurrency limiting，AIMD）：几个帮手同时问同一个模型服务时，
一次放几个进去由实测决定，不写死。

- 上限 cap：服务自己报的能同时处理几个（llama.cpp 的 /props total_slots，第一次问成功以后在后台问一次：
  机器关着时不多等）；不报的（云端、vLLM 这类）用 DEFAULT_CAP。
- 起步就放到 cap。每问完一个，按出字速度（每秒几个 token）调：
  单独一个在算时的速度是基准；几个一起算、单个的速度掉到基准的 SLOW 以下 → 少放一个（乘性减）；
  放满了、速度还在基准的 OK 以上，连着 GROW_AFTER 次 → 多放一个（加性增），最多到 cap。
- 小请求（不想、提示词短：总管判断交给谁）不排队，免得你说一句话要等别人的大问题算完。
- 快请求（不想、不带工具，提示词长一些：闲聊快路）优先：不管名额、不轮流，只等装得下、等正在读的预热读完；
  它等着的时候大请求不插到前面。
- 预热这类可有可无的（step_aside）只在一个请求都没有时才开始；还没开始的，别的请求一来就让路，空下来再补。
  已经开始读的不打断：断开连接服务也照样读完，后来的请求白排一轮队，读好的还可能被挤掉再读一遍。
  大请求、快请求都等它读完再进：单独读常常两秒就完，和一两万词元的快请求一起读时两边都卡一分多钟。小请求照进。
- 一件事交差时的预热（step_aside eager）不等小请求：它们用自己的槽位，不碍事；等它们问完，下一件早就来了。
- 事后整理这类（yielding：总结经验、记忆）也只在一个请求都没有时才开始，做到一半别的请求一来就断开，
  调用方等空下来再从头做：它们一写就是一两分钟，不能让你的下一件事陪着等。
- 做事的大请求不指定槽位（id_slot）：llama.cpp 会把闲着的槽位存走清掉，自己挑槽位时按前缀取回来。
- 顺带的小请求（side：不带工具、提示词不长）固定用最后一两个槽位：让服务自己挑，会占掉大请求的槽位，
  下一问把那一大段取回来要等 40 秒左右；固定以后 1–2 秒。
  也不接着用旧缓存（cache_prompt）：接上了的那次，紧跟着的大请求常常要把几万字整段重读，白等 70 秒，
  它们自己重读几百字只要一秒。
  语音对话例外（keep_prompt）：一句接一句，开头几百字都一样，接上了第一个字早 0.3 秒多；
  夹在大请求之间各测 8 轮，后面的大请求没有变慢。
  开头长的那种（闲聊快路，一万多词元）让服务自己挑：槽位一闲下来就被存走清掉，固定了槽位就取不回来，
  每句都从头读，第一个字要等 11 秒；自己挑的取得回来，不到 1 秒。
  早先量过让它自己挑会拖慢下一个大请求（42 次里 22 次）；照真实顺序重测 9 轮没再出现，原因没查清：
  再慢下来就看 llm_requests.jsonl 里闲聊之后那个大请求的 cached。
- 每问一个顺带的小请求，服务就把一个槽位存进内存缓存，存满了先删最早的：上一次大请求以后夹了 8 个还在，
  12 个必丢，真实任务里 6 个以上就丢过 4 次（共 6 次），下一件事要重读六万多词元、白等一分钟。
  指定槽位、不用缓存、问完清掉都拦不住它存；用一次大请求就排回队尾。所以攒到 CROWDED 个、
  正要做事后整理时先补读一次（refresh，一两秒）。
- 几个槽位共用一份上下文（llama.cpp 的 unified KV cache）：同时算的加起来超过 n_ctx，服务会把正在算的全部判失败。
  所以按估的词元数放行，装不下就等（admission control）；小请求不等，给它们留着 SMALL_ROOM。
- 装不下的两件事按事轮流（时间片）：一件连着问 TURN 秒再换下一件。每换一次，对方的提示就要重读一大段，不能一步一换。
  重读的时间不算在它的 TURN 里；重读得越久，一次就连着做越久（REREAD_TIMES 倍），免得大半时间都花在重读上。
- 超时从轮到它开始算：排队等的时间不算「想太久」（调用方在拿到名额以后才开始计时）。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress

from cyber_worker.engine.ports.llm import LLMCancelled, cancel_event, cancel_on, keeps_prompt

DEFAULT_CAP = 16    # 服务不报能同时处理几个：先当成能同时处理很多，变慢了再往下调
SLOW = 0.5          # 单个请求的出字速度掉到单独算时的这么多以下：放多了
OK = 0.75           # 放满了速度还在这么多以上：可以再试着多放一个
GROW_AFTER = 4      # 连着这么多次又满又快才多放一个（慢慢加，免得来回抖）
LONG_HEAD = 8000     # 系统提示这么多字以上：重读一遍要好几秒
SMALL_CHARS = 12000  # 不想、提示词不到这么多字：小请求，不排队
QUICK_CHARS = 60000  # 不想、不带工具、提示词不到这么多字：快请求，优先（闲聊快路约两万多字）
MIN_OUT = 20        # 出的字太少（几个 token）算不准速度，不拿来调


SIDE_SLOTS = 2       # 留给小请求的槽位最多几个（至少给大请求留一个）
CROWDED = 4          # 上一次大请求以后夹了这么多个小请求：那段长开头快被挤掉了
REFRESH_WAIT = 10.0  # 补读最多等多久（秒）
SMALL_ROOM = 8000    # 给不排队的小请求留的词元数
TURN = 180.0         # 装不下的几件事轮流：一件最多连着问这么久（秒）
REREAD_FROM = 10.0   # 第一个字等了这么久以上：是在重读一大段提示（秒）
REREAD_TIMES = 3     # 一次至少连着做重读时间的这么多倍
TURN_GAP = 20.0      # 轮到的这件这么久没再问（在等画面）：让给下一件；做完了的当场让（hand_over）
KEEP_SIZES = 50      # 记住最近多少件事各占多少
TICK = 1.0           # 等的时候多久看一次轮到没有、叫停没有


class Gate:
    def __init__(self, cap: int = DEFAULT_CAP):
        self.cap = max(1, cap)
        self.limit = self.cap
        self.active = 0
        self.base = 0.0  # 单独一个在算时的出字速度（滑动平均）
        self._good = 0
        self._cond = threading.Condition()
        self.probed = False  # 问过服务能同时处理几个没有
        self.ctx = 0  # 服务的上下文长度（词元数，几个槽位共用）；0 = 没问到，不按它拦
        self.sizer = Sizer()
        self.used = 0  # 正在算的一共占多少词元（估的）
        self.turn = ""  # 装不下时轮到哪件事
        self._since = self._left = 0.0  # 它从什么时候开始的、最近一次问完是什么时候
        self._reread = 0.0  # 最近一次换过来重读了多久
        self._asking = 0  # 它正在算的有几个
        self._sizes: dict[str, int] = {}  # 每件事最近一次占多少
        self._waiting: list[str] = []  # 在等的是哪几件事
        self._quick = 0  # 有几个快请求在等：大请求先让一让
        self._aside: set[threading.Event] = set()  # 还在等着开始的预热：别的请求一来就把它们叫停
        self._warming = 0  # 正在读的预热有几个：大请求、快请求等它读完
        self._last = 0.0  # 最近一次有请求进来或问完的时间（预热不算）
        self.slots = 0  # llama.cpp 报的槽位数（/props total_slots）；0 = 不是 llama.cpp 或还没问到
        self._lanes: dict[int, int] = {}  # 留给小请求的槽位各有几个在用
        self._sides = 0  # 上一次大请求以后夹了几个小请求
        self.refresh: Callable[[], threading.Thread | None] | None = None  # 补读那段长开头（studio 接好）

    def set_cap(self, cap: int) -> None:
        """服务报了能同时处理几个：上限照它定（问不到的 0 不管）。"""
        if cap <= 0:
            return
        with self._cond:
            self.cap = self.slots = cap
            self.limit = min(self.limit, cap)
            self._cond.notify_all()

    @contextmanager
    def lane(self, body: dict) -> Iterator[dict]:
        """小请求：给出写好了槽位的请求（留给它们的里面挑最闲的）；大请求、槽位不到两个的服务原样给回。"""
        aside = self.slots > 1 and side(body)
        try:
            with self._laned(body) if aside else nullcontext(body) as sent:
                yield sent
        finally:
            with self._cond:
                self._sides = self._sides + 1 if aside else 0

    @contextmanager
    def _laned(self, body: dict) -> Iterator[dict]:
        if _long_head(body) and not keeps_prompt():  # 闲聊那一问，想不想都是：开头一万多 Token 每句都一样
            yield {**body, "cache_prompt": True}
            return
        lanes = range(max(1, self.slots - SIDE_SLOTS), self.slots)
        with self._cond:
            # 要留着开头的固定用头一个：换槽位、被别的小请求占过，留着的就没了
            mine = lanes[0] if keeps_prompt() else min(reversed(lanes), key=lambda n: self._lanes.get(n, 0))
            self._lanes[mine] = self._lanes.get(mine, 0) + 1
        try:
            yield {**body, "id_slot": mine, "cache_prompt": keeps_prompt()}
        finally:
            with self._cond:
                self._lanes[mine] -= 1

    def _keep_long_prompt(self) -> None:
        """长开头快被小请求挤掉了：补读一次再往下问。"""
        with self._cond:
            if self._sides < CROWDED or self.refresh is None:
                return
            self._sides = 0  # 几个事后整理一起来：只补一次
        with suppress(Exception):  # 没补上只是下一件慢一点
            if (reading := self.refresh()) is not None:
                reading.join(REFRESH_WAIT)

    def _fits(self, *tokens: int, room: int = SMALL_ROOM) -> bool:
        return not self.ctx or sum(tokens) + room <= self.ctx

    def _my_turn(self, owner: str, tokens: int, now: float) -> bool:
        """装不下的几件事里轮到它没有。没说替哪件事问的、和轮到的那件一起装得下的，不用轮。"""
        if not owner or not self.ctx:
            return True
        spent = now - self._since >= max(TURN, REREAD_TIMES * self._reread)
        if owner == self.turn:
            return not (spent and any(w != owner and not self._fits(self._sizes.get(w, 0), tokens) for w in self._waiting))
        if not self.turn or self._fits(self._sizes.get(self.turn, 0), tokens):
            return True
        return not self._asking and (spent or now - self._left >= TURN_GAP)

    @contextmanager
    def slot(self, small: bool = False, tokens: int = 0, owner: str = "", alone: bool = False,
             quick: bool = False) -> Iterator[int]:
        """拿一个名额（满了、装不下、没轮到就等）；给出拿到时一共几个在算（包括自己）。小请求不等，给出 0。
        tokens：这一问连回答估计占多少词元；owner：替哪件事问的；alone：等别的都算完，单独算；quick：快请求，装得下、没在预热就进。"""
        stop = cancel_event()
        quick = quick and not small and not alone
        aside = getattr(_aside, "on", "")
        background, warming, eager = bool(aside), aside in (WARMING, EAGER), aside == EAGER
        if aside == YIELDING:
            self._keep_long_prompt()
        with self._cond:
            if background:  # 可有可无的：一个别的请求都没有才开始
                if stop is not None:
                    self._aside.add(stop)
            else:
                self._last = time.monotonic()
                for event in self._aside:
                    event.set()
            if background:
                while ((called_off := stop is not None and stop.is_set())
                       or (self.active if eager else self.used) or self._quick or self._waiting):
                    if called_off:
                        self._aside.discard(stop)
                        raise LLMCancelled("给别的请求让路")
                    self._cond.wait(TICK)
                if stop is not None and warming:  # 预热开始读了就读完；事后整理做到一半也能叫停，留在名单里
                    self._aside.discard(stop)
                self._warming += warming
                self.active += 1
            elif quick:
                owner = ""  # 顺带的一问：不算进这件事的轮流
                self._quick += 1
                try:
                    # 它自己就是要先照顾的，不用再给小请求留地方
                    while self._warming or (self.used and not self._fits(self.used, tokens, room=0)):
                        if stop is not None and stop.is_set():
                            raise LLMCancelled("叫停了")
                        self._cond.wait(TICK)
                finally:
                    self._quick -= 1
                    self._cond.notify_all()
                self.active += 1
            elif not small:
                if owner:
                    self._sizes.pop(owner, None)
                    self._sizes[owner] = tokens
                    while len(self._sizes) > KEEP_SIZES:
                        self._sizes.pop(next(iter(self._sizes)))
                    self._waiting.append(owner)
                try:
                    while (self._quick or self._warming or self.active >= self.limit
                           or (self.used and (alone or not self._fits(self.used, tokens)))
                           or not self._my_turn(owner, tokens, time.monotonic())):
                        if stop is not None and stop.is_set():
                            raise LLMCancelled("叫停了")
                        self._cond.wait(TICK)
                finally:
                    if owner:
                        self._waiting.remove(owner)
                self.active += 1
                if owner and owner != self.turn and not (self.turn and self._fits(self._sizes.get(self.turn, 0), tokens)):
                    self.turn, self._since, self._asking = owner, time.monotonic(), 0
            together = 0 if small else self.active
            self.used += tokens
            mine = bool(owner) and not small and owner == self.turn
            self._asking += mine
        try:
            yield together
        finally:
            with self._cond:
                self.used -= tokens
                self.active -= background or not small
                self._warming -= warming
                if background and stop is not None:
                    self._aside.discard(stop)
                if not background:
                    self._last = time.monotonic()
                if mine and owner == self.turn:
                    self._asking -= 1
                    self._left = time.monotonic()
                self._cond.notify_all()

    def reread(self, owner: str, seconds: float) -> None:
        """这一问等第一个字等了多久：很久就是换过来重读了一遍，不算在轮到它的时间里。"""
        with self._cond:
            if owner and owner == self.turn and seconds >= REREAD_FROM:
                self._reread = seconds
                self._since += seconds

    def hand_over(self, owner: str) -> None:
        """这件事做完了：轮到它的话马上让出来，在等的不用再等满 TURN_GAP。"""
        with self._cond:
            self._sizes.pop(owner, None)
            if owner and owner == self.turn and not self._asking:
                self.turn = ""
                self._cond.notify_all()

    def wait_idle(self, seconds: float) -> None:
        """等到这么久一个请求都没有（预热不算）。"""
        with self._cond:
            while self.used or self._quick or self._waiting or time.monotonic() - self._last < seconds:
                self._cond.wait(TICK)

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


_aside = threading.local()
WARMING, EAGER, YIELDING = "warming", "eager", "yielding"


@contextmanager
def step_aside(event: threading.Event, eager: bool = False) -> Iterator[None]:
    """这条线程上的请求可有可无（预热）：还没开始读时别的请求一来，event 就置位（抛 LLMCancelled）；开始读了就读完。
    eager：只等大请求，不等小请求。"""
    with _in_background(EAGER if eager else WARMING, event):
        yield


@contextmanager
def yielding() -> Iterator[None]:
    """这条线程上的请求是事后整理：空闲时才开始，做到一半别的请求一来就断开（抛 LLMCancelled），调用方等空下来再从头做。"""
    with _in_background(YIELDING, threading.Event()):
        yield


@contextmanager
def _in_background(kind: str, event: threading.Event) -> Iterator[None]:
    before = getattr(_aside, "on", "")
    _aside.on = kind
    try:
        with cancel_on(event):
            yield
    finally:
        _aside.on = before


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
    def ask() -> None:
        n, gate.ctx = limits(base_url)
        gate.set_cap(n)

    threading.Thread(target=ask, daemon=True, name="llm-slots").start()


def probe_now(gate: Gate, base_url: str) -> None:
    """预热之前就在当前线程问：不知道上下文多长时闸门不拦，预热和第一件事的第一问会一起从头读同一大段，加起来装不下。"""
    if gate.probed:
        return
    n, ctx = limits(base_url)
    if ctx:
        gate.probed, gate.ctx = True, ctx
    gate.set_cap(n)


def limits(base_url: str) -> tuple[int, int]:
    """服务自己报的（能同时处理几个请求，上下文多长）：llama.cpp 的 /props；问不到是 0。
    槽位共用还是各有一份它不说，当成共用的算：各有一份时只是两个大提问不同时算，共用时不这样会一起失败。"""
    root = base_url.rstrip("/").removesuffix("/v1")
    try:
        with urllib.request.urlopen(f"{root}/props", timeout=3) as resp:
            got = json.load(resp)
            return int(got.get("total_slots") or 0), int((got.get("default_generation_settings") or {}).get("n_ctx") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0, 0


def free_idle(base_url: str) -> int:
    """闲着的槽位还留着上一件事读过的内容（缓存），也占着共用的上下文：不腾掉，单独问也装不下。
    给每个闲着的槽位问一句最短的、不用缓存，里面的就换掉了。返回腾出多少词元；不是 llama.cpp 或腾不了是 0。"""
    root, freed = base_url.rstrip("/").removesuffix("/v1"), 0
    try:
        with urllib.request.urlopen(f"{root}/slots", timeout=3) as resp:
            slots = json.load(resp)
        for one in slots:
            held = int(one.get("n_prompt_tokens") or 0)
            if one.get("is_processing") or held < HELD_MIN:
                continue
            body = {"prompt": "1", "id_slot": one["id"], "n_predict": 1, "cache_prompt": False}
            with urllib.request.urlopen(urllib.request.Request(
                    f"{root}/completion", data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"}), timeout=FREE_WAIT):
                freed += held
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        pass
    return freed


HELD_MIN = 500    # 闲着的槽位至少留着这么多词元才值得腾
FREE_WAIT = 20.0  # 腾一个槽位最多等多久（秒）
CHARS_PER_TOKEN = 1.5  # 还没量过时估一个词元几个字：中文约一个半字，往多里估
OUT_ROOM = 4000        # 没说最多写多少时，给想和回答留的词元数
QUICK_OUT = 1500       # 闲聊的回答就几百个：按 4000 留，正干着活时常常要等整整一步才进得去
IMAGE_TOKENS = 1500    # 一张图大约占多少词元
MEASURE_FROM = 10000   # 提示词至少这么多字才拿来量一个词元几个字


class Sizer:
    """估一个请求占多少词元；每次问完用服务报的实数校准。"""

    def __init__(self) -> None:
        self.per_token = CHARS_PER_TOKEN

    @staticmethod
    def _measure(body: dict) -> tuple[int, int]:
        """（文字多少字，几张图）：图片的 base64 不算字。"""
        chars, images = len(json.dumps(body.get("tools") or [], ensure_ascii=False)), 0
        for m in body.get("messages") or []:
            content = m.get("content")
            parts = content if isinstance(content, list) else []
            pics = [p for p in parts if isinstance(p, dict) and p.get("type") != "text"]
            images += len(pics)
            kept = {**m, "content": [p for p in parts if p not in pics]} if pics else m
            chars += len(json.dumps(kept, ensure_ascii=False))
        return chars, images

    def tokens(self, body: dict) -> int:
        chars, images = self._measure(body)
        room = QUICK_OUT if quick(body) else OUT_ROOM
        return int(chars / self.per_token) + images * IMAGE_TOKENS + min(body.get("max_tokens") or room, room)

    def learn(self, body: dict, prompt: int) -> None:
        """服务报的提示词元数（含缓存命中的）。"""
        chars, images = self._measure(body)
        if prompt > 0 and not images and chars >= MEASURE_FROM:
            self.per_token = 0.7 * self.per_token + 0.3 * max(0.5, min(6.0, chars / prompt))


def _no_thinking(body: dict) -> bool:
    return not (body.get("chat_template_kwargs") or {}).get("enable_thinking", True)


def _chars(body: dict) -> int:
    return len(json.dumps(body.get("messages") or [], ensure_ascii=False))


def _long_head(body: dict) -> bool:
    """系统提示本身就很长的：那一段每次都一样，值得接着用。读到的长材料放在用户消息里，不算。"""
    first = (body.get("messages") or [{}])[0]
    return first.get("role") == "system" and len(str(first.get("content") or "")) >= LONG_HEAD


def small(body: dict) -> bool:
    """不想、提示词短：总管判断这类几秒的小请求。"""
    return _no_thinking(body) and _chars(body) < SMALL_CHARS


def side(body: dict) -> bool:
    """顺带的小请求：不带工具、提示词不太长（闲聊快路、总管判断、总结经验、起名），想不想都算。"""
    return not body.get("tools") and _chars(body) < QUICK_CHARS


def quick(body: dict) -> bool:
    """不想、不带工具、提示词不太长：闲聊快路这类用户在等着看的。"""
    return _no_thinking(body) and not body.get("tools") and _chars(body) < QUICK_CHARS
