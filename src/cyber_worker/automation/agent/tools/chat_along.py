"""chat_along：在打开着的聊天里跟对方一来一回地聊：盯新消息 → 想一句 → 打字发出 → 核对发出去没有 → 接着盯。

中间不回到规划：每一句只问模型一个小问题（engine/chat_along）。对方走了、该停、你插话、发没发出去说不准，就交回规划。
一句只发一次：没核对到也不重发。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.locator.text import normalize
from cyber_worker.engine import planner
from cyber_worker.engine.chat_along import Line, Move

ROUNDS = 12        # 没说聊几句时
OPEN_WAIT = 5.0    # 打开聊天谁都没说话，等这么久就先开口
QUIET = 90.0       # 秒：对方这么久没说新的，交回去决定
LOOK_GAP = 1.0     # 盯新消息时隔多久看一次
SETTLE = 0.6       # 点了输入框、发出去以后等画面跟上
SENT_WAIT = 6.0    # 最多等这么久看见自己那句
NO_ANSWER = 3      # 模型连着这么多次没给出能用的话就不聊了
SEND_WORD = re.compile(r"(?:发送|發送|傳送|送出|发出|send)(?:（.*）)?", re.I)
ASK_NOTE = "先用 ask_user 问用户怎么回（写清对方说了什么），他答了再接着聊，how 里写上他的意思。"
NONE_NOTE = "到现在一句都没发出去，还没聊上：先看画面弄清为什么，再试；交差时照实说没聊成，不能说聊过了。"
SUM_NOTE = ("全部聊完交差时给用户一个小结：聊了什么、对方是什么样的人、有没有要他接着办的事，不用逐句抄。"
            "那些话是你自己说的，不是用户说的：写「我」和「它 / 对方」，不写「你」。")
SIDES = ((0.42, "左"), (0.58, "中"), (float("inf"), "右"))
ADDRESS = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:[/?#]\S*)?", re.A)  # 整格只有一个网址
WRAP, WRAP_SHARE = 60.0, 0.2  # 快到点时收尾：最后这么多秒，短的按总时长的这个份额
ALIGNED = 24.0      # 同一边的消息右边对得这么齐（点）
TYPE_TRIES = 3      # 字没打全最多打几遍（还没发，重打不会发两遍）
BOX_NAME = re.compile(r"^输入框(?:（[^）]*）)?[：:\s]*")
AGAIN, AGAIN_WAIT = 2, 6.0  # 有新字却说没新话时，再问几次、隔多久
EMPTY_BOX = re.compile(r"输入框(?:（[^）]*）)?[：:\s]*")
STILL = "「{}」还在输入框里，没发出去"
PROOF = 12         # 核对时认自己那句的头几个字
ALIKE = 0.7        # 认出来的字和自己那句对上这么多就算（截图认字会错一两个）


def is_address(label: str) -> bool:
    """浏览器的地址栏（框里只有一个网址）：不是聊天的输入框，绝不能把话打进去。"""
    inside = re.sub(r"（(?:已选中|选中|没选|已选)）", "", label.removeprefix("输入框")).strip("：: ")
    return label.startswith("输入框") and bool(ADDRESS.fullmatch(inside))


def lines_of(driver: Any) -> list[Line]:
    """画面上带字的每一项，写上在窗口的哪一边（聊天里两边的话就靠它分）。"""
    geo, out = driver.geometry(), []
    for ref, label in driver.elements():
        rect = driver.rect(ref)
        if rect is None or not label.strip() or is_address(label):
            continue
        at = (rect[0] + rect[2] / 2 - geo.x) / max(geo.width, 1)
        out.append(Line(ref, next(name for edge, name in SIDES if at < edge), label.strip()))
    return out


def words(lines: list[Line]) -> list[str]:
    """比较画面变没变：只看字，不看编号；数字单独变（时间、在线人数）不算。"""
    return sorted(w for x in lines if (w := re.sub(r"[\d\s:：,.]+", "", normalize(x.text))))


def says(line: Line, text: str) -> bool:
    """这一项是不是写着自己那句（长的只看开头）。"""
    head, label = normalize(text)[:PROOF], normalize(line.text)
    if head in label:
        return True
    same = sum(m.size for m in SequenceMatcher(None, head, label, autojunk=False).get_matching_blocks())
    return len(head) >= 4 and same / len(head) >= ALIKE


def answered(before: list[Line], now: list[Line], mine: str) -> bool:
    """发出去的工夫，对方那边已经冒出新话了。"""
    old = set(words([x for x in before if x.side != "右"]))
    return bool(set(words([x for x in now if x.side != "右" and not says(x, mine)])) - old)


@dataclass
class ChatSession:
    """一件事里连着聊的状态：几次 chat_along（换了人、问过用户再接着聊）共用一个计时。"""
    minutes: float = 0.0   # 用户说好聊多久；0 = 没说
    end: float = 0.0       # 到什么时候为止（chat_clock）
    heard: int = 0         # 定下时间时用户说过几句话：他后来又说了，才能重新定时间
    paused: float = 0.0    # 停下来问用户的时刻：等他回话的工夫不算在聊的时间里
    sent: int = 0          # 一共发出去几句
    log: list[tuple[str, str]] = field(default_factory=list)
    wrote: list[str] = field(default_factory=list)  # 发出去时框里实际的字（和想发的可能差一两个字）

    def left(self, now: float) -> float:
        return self.end - now if self.minutes else float("inf")

    def set(self, minutes: float, now: float, heard: int) -> str:
        """开始或接着计时；时间已经用完返回原因。"""
        if self.paused:
            self.end, self.paused = self.end + now - self.paused, 0.0
        if minutes and (not self.minutes or (heard > self.heard and (self.left(now) <= 0 or minutes != self.minutes))):
            self.minutes, self.end, self.heard = minutes, now + minutes * 60, heard
        if not self.sent:  # 还没说上话：时间从第一句发出去开始算
            self.end = now + self.minutes * 60
        return f"说好的 {self.minutes:g} 分钟已经聊满了，不再聊了" if self.left(now) <= 0 else ""

    def spoke(self, now: float) -> None:
        if not self.sent:
            self.end = now + self.minutes * 60
        self.sent += 1

    def wrap_at(self) -> float:
        """从什么时候起该收尾、道别了。"""
        return self.end - min(WRAP, self.minutes * 60 * WRAP_SHARE) if self.minutes else float("inf")


def on_my_side(lines: list[Line]) -> list[str]:
    """右边（用户自己那边）的字，输入框不算。"""
    return [x.text for x in lines if x.side == "右" and not x.text.startswith("输入框") and len(normalize(x.text)) >= 2
            and not SEND_WORD.fullmatch(x.text.strip())]


class ChatAlongTools:
    """LiveRunner 的一部分（mixin）。"""
    next_line: Callable[..., Move | None] | None = None  # 想下一句：工作室给
    chat_clock: Callable[[], float] = staticmethod(time.monotonic)
    _begin: Callable[..., Any]
    _check: Callable[[], None]
    _sleep: Callable[[float], None]
    _mark: Callable[..., float]
    _type_text: Callable[..., None]
    _inbox: Any

    def _chat_along(self, run, d, driver, screen) -> str:
        a = d.args
        how, minutes = f"{a['how']}（用户原话：{a.get('said') or '没写'}）", float(a.get("minutes") or 0)
        chat = run.chat = run.chat or ChatSession()
        if over := chat.set(minutes, self.chat_clock(), len(run.talk)):
            return f"连着聊：{over}（一共发了 {chat.sent} 句）"
        rounds = int(a.get("rounds") or (0 if chat.minutes else ROUNDS))  # 说了时间没说句数：只看时间
        sent, why, ask, mine = 0, "", "", ""
        self._begin(run, "看看聊到哪了", d.think)
        lines, blank, heard_at = lines_of(driver), 0, self.chat_clock()
        if not any(says(x, text) for x in lines for who, text in chat.log[-6:] if who == "我"):
            chat.log = []  # 画面上没有刚才发过的话：换了一个人，从头聊
        log, start, waited = chat.log, len(chat.log), False
        before: list[Line] = []  # 上一句发出去之前的画面
        again = 0
        known = set(on_my_side(lines))  # 开始前右边就有的，不算用户新说的
        scene = str(a.get("scene") or "")
        extra = {"scene": scene} if scene else {}
        if scene and not log:
            opener = self._scene_line(how, lines, log, scene)
            if failed := self._say_line(run, driver, screen, opener, lines, 0, chat):
                why = failed
            else:
                log.append(("我", scene))
                chat.spoke(self.chat_clock())
                heard_at = self.chat_clock()
                before, lines = lines, lines_of(driver)
                if not answered(before, lines, scene):
                    lines, why = self._await_reply(driver, lines, heard_at, chat.wrap_at())
        while not why:
            self._check()
            if not self._inbox.empty():
                why = "用户插话了，先听他说"
                break
            closing = "time" if self.chat_clock() >= chat.wrap_at() else "last" if rounds > 2 and sent + 1 >= rounds else ""
            own = self._typed_by_user(driver, lines, chat, known)
            old = {x.text for x in before}
            fresh = [x.text for x in lines if x.text not in old and not any(says(x, text) for text in self._mine(chat))
                     and not SEND_WORD.fullmatch(x.text.strip())] if before else []
            move = self.next_line(how, lines, log, closing=closing, own=own, fresh=fresh, silent=not log and waited,
                                  style=str(a.get("style") or ""), **extra) if self.next_line is not None else None
            if move is None:
                blank += 1
                if blank >= NO_ANSWER:
                    why = "没想出能发的话"
                    break
            else:
                blank = 0
                if move.theirs and ("对方", move.theirs) not in log[-1:]:
                    log.append(("对方", move.theirs))
                    heard_at = self.chat_clock()
                if move.mine and own:
                    why, mine = "用户自己在聊天里回了，他来聊，不再替他发", move.mine
                    log.append(("用户自己", mine))
                    break
                if move.ask:
                    why = ask = move.ask
                    chat.paused = self.chat_clock()
                    break
                if move.stop:
                    why = move.stop
                    break
                if move.text:
                    if not self._inbox.empty():  # 想的时候用户又说话了：这句先不发
                        continue
                    failed = self._say_line(run, driver, screen, move, lines, sent + 1, chat)
                    if failed:
                        why = failed
                        break
                    log.append(("我", move.text))
                    sent, again, fresh = sent + 1, 0, []
                    chat.spoke(self.chat_clock())
                    heard_at = self.chat_clock()
                    if rounds and sent >= rounds:
                        why = f"说好的 {rounds} 句聊完了"
                        break
                    if closing:
                        why = f"说好的 {chat.minutes:g} 分钟聊满了，道过别了"
                        break
                    before, lines = lines, lines_of(driver)
                    if answered(before, lines, move.text):
                        continue
                elif closing == "time" and self.chat_clock() >= chat.end:
                    why = f"说好的 {chat.minutes:g} 分钟聊满了"
                    break
            if fresh and again < AGAIN:  # 有新冒出来的字、却说没新话：可能是还没出完，也可能看漏了，过几秒再问一次
                again += 1
                lines, why = self._await_reply(driver, lines, heard_at, self.chat_clock() + AGAIN_WAIT)
                continue
            until = chat.end if closing == "time" else chat.wrap_at()
            opening = not log and not waited  # 谁都没说话：对方可能也在等，过一会儿提醒模型先开口
            lines, why = self._await_reply(driver, lines, heard_at, self.chat_clock() + OPEN_WAIT if opening else until)
            waited = waited or opening
        talk = "\n".join(f"{who}：{text}" for who, text in log[start:]) or "还没说上话"
        left = chat.left(self.chat_clock())
        rest = f"说好的 {chat.minutes:g} 分钟还剩 {max(left, 0) / 60:.1f} 分钟，接着聊就再用一次，程序接着计时。" \
            if chat.minutes and left > 0 and not mine else ""
        notes = (ASK_NOTE if ask else "") + (SUM_NOTE if chat.sent else "" if ask else NONE_NOTE)
        sent_words = f"开场 1 句、来回 {sent} 句" if scene and chat.sent > sent else f"{sent} 句"
        return (f"连着聊：发了 {sent_words}，停下是因为：{why}。{rest}{notes}"
                f"聊的内容：\n{planner.as_data(talk)}")

    def _scene_line(self, how: str, lines: list[Line], log: list, scene: str) -> Move:
        """开场那段由程序原样发；认不出输入框（截图认字的画面）时问一次模型框在哪。"""
        if any(x.text.startswith("输入框") for x in lines) or self.next_line is None:
            return Move(text=scene)
        move = self.next_line(how, lines, log, silent=True)
        return Move(text=scene, input=move.input if move else "")

    def _typed_by_user(self, driver, lines: list[Line], chat: ChatSession, known: set[str]) -> list[str]:
        """右边新冒出来、不是我们发的话。得像聊天里的一条：和自己这边已有的消息右边对齐、在最后一条下面、在输入框上面；
        窗口角落的标签、按钮不算。自己这边一条都没有时没法比，不判断。"""
        mine = self._mine(chat)
        ours = [r for x in lines if (x.text in known or any(says(x, t) for t in mine)) and x.side == "右"
                and x.text in on_my_side([x]) and (r := driver.rect(x.ref)) is not None]
        if not ours:
            return []
        last = max(r[1] for r in ours)
        edges = [r[0] + r[2] for r in ours]
        boxes = [r[1] for x in lines if EMPTY_BOX.fullmatch(x.text) and (r := driver.rect(x.ref)) is not None]
        floor = max(boxes, default=float("inf"))
        out = []
        for x in lines:
            if x.text in known or not on_my_side([x]) or any(says(x, t) for t in mine):
                continue
            r = driver.rect(x.ref)
            if r is not None and last < r[1] < floor and any(abs(r[0] + r[2] - e) <= ALIGNED for e in edges):
                out.append(x.text)
        return out

    @staticmethod
    def _mine(chat: ChatSession) -> list[str]:
        return [*(text for who, text in chat.log if who == "我"), *chat.wrote]

    def _await_reply(self, driver, before: list[Line], heard_at: float, until: float) -> tuple[list[Line], str]:
        """等画面上的字变了，或者到了 until（该收尾、时间到了）；太久没动静返回原因。"""
        was = words(before)
        while True:
            self._check()
            if not self._inbox.empty():
                return before, ""
            now = lines_of(driver)
            if now and words(now) != was:
                self._sleep(LOOK_GAP)  # 对方可能连着发：再看一眼，拿稳下来的
                return lines_of(driver) or now, ""
            if self.chat_clock() >= until:
                return before, ""
            if self.chat_clock() - heard_at > QUIET:
                return before, f"对方 {QUIET:.0f} 秒没说新的"
            self._sleep(LOOK_GAP)

    def _say_line(self, run, driver, screen, move: Move, lines: list[Line], n: int, chat: ChatSession) -> str:
        """点输入框、打字、发出去，核对画面上有没有。成了返回空，不成返回原因（不重发）。"""
        left = chat.left(self.chat_clock())
        name = (f"回第 {n} 句" if n else "先说好演什么") + (f"，还剩 {max(1, round(left / 60))} 分钟" if chat.minutes else "")
        first = "先开个头" if n else "先跟对方把戏讲好，它接了再开演"
        think = f"对方说：{move.theirs}" if move.theirs else "接着聊" if chat.log else first
        step = self._begin(run, name, think, "type")
        box = move.input or next((x.ref for x in reversed(lines) if x.text.startswith("输入框")), "")
        text = move.text
        if not box:
            step.failed = True
            return "没找到输入框"
        had = sum(says(x, text) for x in lines)
        try:
            self._sleep(self._mark(step, screen, driver.rect(box)))
            self._check()
            for _ in range(TYPE_TRIES):
                driver.click(box)
                self._sleep(SETTLE)
                self._type_text(step, driver, text, text, "talk")
                self._sleep(SETTLE)
                self._check()
                typed = lines_of(driver)
                written = [x for x in typed if says(x, text)]
                boxes = [x for x in typed if x.text.startswith("输入框")]
                # 弹出键盘以后控件会重排，框的编号跟着变：写着这句的那个框就是它
                inside = next((x for x in boxes if x.ref == box), None) or next((x for x in boxes if says(x, text)), None)
                if inside is not None:
                    box = inside.ref
                if inside is None or normalize(text) in normalize(inside.text):
                    break
                # 网页忙着出字时会漏掉几个键：再点一次框、整句重打（电脑上重点以后打字会替换旧的；设备上是接着写，只在框空时重打）
                if getattr(driver, "pastes_only", lambda: False)() and not EMPTY_BOX.fullmatch(inside.text):
                    break
            filled = inside is not None and says(inside, text)
            if inside is not None and filled and (put := BOX_NAME.sub("", inside.text)) != text:
                chat.wrote.append(put)
            if inside is not None and filled:
                written = [inside]
            elif len(written) <= had:
                step.failed = True
                return f"「{text}」没打进输入框（还没发）：先看画面"
            place = driver.rect(written[-1].ref)  # 刚打进去的在最下面：输入框现在的位置（弹出键盘以后会上移）
            if not self._inbox.empty():
                step.failed = True
                return f"用户插话了，这句打好了还没发（在输入框里）：「{text}」"
            self._press_send(driver, typed)
            step.hit = True
            failed = self._confirm_sent(driver, text, box, place, -1 if filled else had)
            # 字原样还在框里 = 那一下没点上（按钮正在挪、还没变成能点的）：照现在的画面再点一次，不会发重
            if failed.startswith(STILL.format(text)) and filled and self._inbox.empty():
                now = lines_of(driver)
                if any(x.ref == box and x.text.startswith("输入框") and says(x, text) for x in now):
                    self._check()
                    self._press_send(driver, now)
                    failed = self._confirm_sent(driver, text, box, place, -1)
        except LiveError as e:
            step.failed = True
            return f"发这句的时候出错了：{e}"
        step.failed = bool(failed)
        return failed

    @staticmethod
    def _press_send(driver, lines: list[Line]) -> None:
        button = next((x for x in reversed(lines) if SEND_WORD.fullmatch(x.text)), None)
        if button is not None:
            driver.click(button.ref)
        else:
            driver.press_key("Enter")

    def _confirm_sent(self, driver, text: str, box: str, place, had: int) -> str:
        """聊天里多出自己那句、打字的那个框里没有了，才算发出去。
        只看打字的那一个框：有的网页发出去的消息也是能编辑的文字框。截图认字的没有输入框这一项，才看原来那个位置
        （键盘收起来，发出去的那句会正好落到那里）。
        had：打字之前画面上已经有几句一样的；-1 = 看见字进了那个框，框空了就是发出去了。"""
        until = self.chat_clock() + SENT_WAIT
        while True:
            self._sleep(SETTLE)
            now = lines_of(driver)
            mine = [x for x in now if says(x, text)]
            typed_in = next((x for x in now if x.ref == box and x.text.startswith("输入框")), None)
            if typed_in is None:  # 键盘收起来以后控件重排、编号变了：画面上最下面的输入框就是它
                boxes = [(r[1], x) for x in now if x.text.startswith("输入框") and (r := driver.rect(x.ref)) is not None]
                typed_in = max(boxes, key=lambda b: b[0])[1] if boxes else None
            still = typed_in in mine if typed_in is not None else any(self._at(driver.rect(x.ref), place) for x in mine)
            if not still and len(mine) > had:
                return ""
            if self.chat_clock() > until:
                return (STILL.format(text) if still else f"「{text}」发没发出去没看准") + "：先看画面，不要直接再发一遍"

    @staticmethod
    def _at(rect, place) -> bool:
        """在输入框原来那一行上。"""
        return rect is not None and place is not None and place[1] <= rect[1] + rect[3] / 2 <= place[1] + place[3]


@tool("chat_along", window=True)
def _do_chat_along(rt, c: Turn) -> None:
    if c.run.unattended:
        c.done.append("chat_along 失败：定时任务里用户不在跟前，不能替他直接聊；写好用 to_review")
        return
    c.done.append(rt._chat_along(c.run, c.d, c.driver, c.screen))
    c.acted = True
