"""在几种做法里让用户挑一个（multiple-choice question）。

- `clean_options`：模型给的选项整理好（最多 MAX_OPTIONS 项，按它排的顺序，第一项 = 它推荐的）；
- `pick`：用户的回答对上第几项（「1」「选二」「第二个」、说出某一项的名字），对不上 → None，原话交给模型；
- `situation_of`：程序自己认得出的情况（只发来一个链接 / 一个本机文件），别的情况由模型在提问时带上名字；
- `Habits`：同一种情况连着 LEARN_AFTER 次选了同一项 = 学到一个偏好（habit learning from explicit choices），
  以后遇到就照做，不再问。记录在 RecordStore（state.db 的 choice 一类）里，一种情况一条。
"""
from __future__ import annotations

import datetime
import re
import unicodedata
from collections.abc import Iterable

from cyber_worker.engine.links import complete_links
from cyber_worker.engine.ports.memory import RecordStore

MAX_OPTIONS = 3          # 选项最多几项：第一项是推荐的，页面标「推荐」
LEARN_AFTER = 2          # 连着几次选同一项就记成偏好
KEEP = 10                # 一种情况留最近几次的选择
TITLE_MAX = 30
DETAIL_MAX = 80
CHANGE_MAX, CHANGES_MAX = 12, 3  # 选项上的「会改哪几条」：每条几个字，最多几条
_DIGITS = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}
_BY_NUMBER = re.compile(r"(?:我)?(?:选|要|就|用|是)?(?:第)?([1-5一二两三四五])(?:个|项|号|种)?(?:吧|啊|呀|的|那个|这个)?")
_ONLY_LINK = re.compile(r"\s*https?://\S+\s*")
_ONLY_FILE = re.compile(r"\s*(?:~?/\S+|[A-Za-z]:\\\S+)\.\w{1,5}\s*")
SITUATIONS = {"link": "只发来一个链接、没说要做什么", "file": "只发来一个本机文件、没说要做什么"}


def clean_options(raw: object) -> list[dict]:
    """[{title, detail}]：去空、去重（按做法名），最多 MAX_OPTIONS 项，顺序照模型给的。"""
    out: list[dict] = []
    for o in raw if isinstance(raw, list) else []:
        if isinstance(o, str):
            o = {"title": o}
        if not isinstance(o, dict):
            continue
        title = str(o.get("title") or "").strip()[:TITLE_MAX]
        if title and all(_norm(title) != _norm(x["title"]) for x in out):
            one = {"title": title, "detail": str(o.get("detail") or "").strip()[:DETAIL_MAX]}
            changes = [str(c).strip()[:CHANGE_MAX] for c in o.get("changes") or [] if str(c).strip()][:CHANGES_MAX]
            if changes:
                one["changes"] = changes  # 改设置的选项：会改哪几条（「脾气 −2」），页面画成小标签
            if o.get("danger") is True:
                one["danger"] = True  # 删东西前确认的「删除」：页面画成红色
            out.append(one)
    return out[:MAX_OPTIONS]


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s，。,.!！?？、:：;；「」\"'“”‘’（）()]+", "", text)


def same(a: str, b: str) -> bool:
    return _norm(a) == _norm(b)


def pick(reply: str, options: list[dict]) -> int | None:
    """回答对上第几项（从 0 数）：序号（「2」「选二」「第二个」），或者说出了正好一项的名字。对不上 → None。"""
    if not options:
        return None
    said = _norm(reply)
    m = _BY_NUMBER.fullmatch(said)
    if m:
        n = _DIGITS[m.group(1)]
        return n - 1 if n <= len(options) else None
    named = [i for i, o in enumerate(options) if _norm(o["title"]) and _norm(o["title"]) in said]
    if len(named) == 1:
        return named[0]
    short = re.sub(r"^(?:我)?(?:选|要|就|用)?|(?:吧|啊|呀|的|就行|好了)+$", "", said)  # 「打开网页吧」→ 打开网页
    inside = [i for i, o in enumerate(options) if len(short) >= 2 and short in _norm(o["title"])]
    return inside[0] if len(inside) == 1 else None


_MARK = re.compile(r"(?:^|(?<=[\s：:，,；;。？?]))([1-5])\s*[)）.、:：]\s*")


def options_in(question: str) -> tuple[str, list[dict]]:
    """模型把选项写在一句话里（「你是想：1）打开网页；还是 2）视频分析？」）：拆成 (问题, 选项)。拆不出两项 → (原话, [])。"""
    marks = list(_MARK.finditer(question))
    if len(marks) < 2 or [int(m.group(1)) for m in marks] != list(range(1, len(marks) + 1)):
        return question, []
    head = question[:marks[0].start()].strip().rstrip("：:，,")
    parts = []
    for m, nxt in zip(marks, [*marks[1:], None], strict=True):
        text = question[m.end():nxt.start() if nxt else len(question)]
        text = re.sub(r"(?:[；;，,。]?\s*(?:还是|或者|或)?\s*)$", "", text.strip()).strip()
        if nxt is None:
            text = re.sub(r"[？?。！!]?\s*(?:说一声|告诉我|选一个|回个数字)?[。！!？?]*$", "", text).strip()
        title, _, detail = text.partition("：") if "：" in text else text.partition(":")
        parts.append({"title": title.strip(), "detail": detail.strip()})
    options = clean_options(parts)
    return (head or question, options) if len(options) >= 2 else (question, [])


def recommends(options: list[dict]) -> bool:
    """第一项算不算推荐：删东西前的确认（删除 / 算了）不推荐哪一边。"""
    return bool(options) and not any(o.get("danger") for o in options)


def as_text(question: str, options: list[dict]) -> str:
    """没法画按钮的地方（飞书、钉钉、Telegram 这类聊天软件）：选项一项一行写出来，回序号就能选（pick 认得出来）。"""
    if not options:
        return question
    lines = [f"{i}. {o['title']}" + ("（推荐）" if i == 1 and recommends(options) else "")
             + (f"：{o['detail']}" if o.get("detail") else "") for i, o in enumerate(options, 1)]
    return "\n".join([question, *lines, "回个序号就行，直接说也可以"])


def situation_of(task: str) -> str:
    """程序自己认得出的情况：只发来一个链接 / 一个本机文件；别的返回空（由模型给情况名）。"""
    task = complete_links(task)
    if _ONLY_LINK.fullmatch(task):
        return SITUATIONS["link"]
    if _ONLY_FILE.fullmatch(task):
        return SITUATIONS["file"]
    return ""


OVERRULED = "（改过）"  # 照偏好做时被用户改了、又对不上哪一项：只用来打断「连着几次一样」


class Habits:
    """每种情况最近几次选了什么；连着 LEARN_AFTER 次一样 = 偏好。"""

    def __init__(self, store: RecordStore) -> None:
        self.store = store

    def _picks(self, situation: str) -> list[str]:
        return [str(r.get("title", "")) for r in self.store.load(situation) if r.get("title")]

    def prefer(self, situation: str) -> str:
        """这种情况的偏好（连着几次都选的那项）；还没有 → 空。"""
        if not situation:
            return ""
        last = self._picks(situation)[-LEARN_AFTER:]
        got = last[0] if len(last) == LEARN_AFTER and len(set(last)) == 1 else ""
        return "" if got == OVERRULED else got

    def overrule(self, situation: str, said: str) -> str:
        """照偏好做的事被用户中途改了：这次算他选了别的，偏好作废（下次重新问）。说的话对得上以前选过的某一项就记那一项。
        返回作废的偏好；本来就没有偏好 → 空。"""
        habit = self.prefer(situation)
        if not habit:
            return ""
        known = list(dict.fromkeys(t for t in self._picks(situation) if t != OVERRULED))
        i = pick(said, [{"title": t} for t in known])
        title = known[i] if i is not None and known[i] != habit else OVERRULED
        rows = [*self.store.load(situation), {"title": title, "at": datetime.date.today().isoformat()}][-KEEP:]
        self.store.save(rows, situation)
        return habit

    def vote(self, situation: str, title: str) -> bool:
        """记下这次选的；这一次让偏好变成了它（新学到或改过来）→ True。"""
        if not situation or not title:
            return False
        before = self.prefer(situation)
        rows = [*self.store.load(situation), {"title": title, "at": datetime.date.today().isoformat()}][-KEEP:]
        self.store.save(rows, situation)
        now = self.prefer(situation)
        return bool(now) and now != before

    def forget(self, situation: str) -> None:
        self.store.delete(situation)

    def held(self, situation: str, memory: Iterable[str]) -> str:
        """现在算数的偏好：以记忆为准。记忆里那一句被删了，偏好就作废，
        选择记录一起清掉（不然下一次选完马上又记回来）。"""
        got = self.prefer(situation) if situation else ""
        if got and not any(m.startswith(f"{situation}时：") for m in memory):
            self.forget(situation)
            return ""
        return got


def habit_line(situation: str, title: str) -> str:
    """记进记忆里的那一句（模型以后看得到，人格页 › 记忆里也看得到）。"""
    return f"{situation}时：用户要「{title}」"
