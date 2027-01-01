"""在几种做法里让用户挑一个（multiple-choice question）。

- `clean_options`：模型给的选项整理好（最多 MAX_OPTIONS 项，按它排的顺序；它有把握的那项标了 recommend）；
- `pick`：用户的回答对上第几项（「1」「选二」「第二个」、说出某一项的名字），对不上 → None，原话交给模型；
- `situation_of`：程序自己认得出的情况（只发来一个链接 / 一个本机文件），别的情况由模型在提问时带上名字；
- `clean_questions` / `pick_many` / `answer_text`：一次问几道题（multi-question form，和 Claude Code 的 AskUserQuestion 一样：
  1–4 题，每题 2–4 个选项，一个 ≤ HEADER_MAX 字的小标签），后面的题可以带 `show_if`（前面某题选了某项才问，conditional logic）；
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

MAX_OPTIONS = 4          # 选项最多几项（两个候选 + 都要 + 算了 正好四项）；模型标了 recommend 的那项页面标「推荐」
LEARN_AFTER = 3          # 连着几次选同一项就记成偏好
KEEP = 10                # 一种情况留最近几次的选择
TITLE_MAX = 30
DETAIL_MAX = 80
CHANGE_MAX, CHANGES_MAX = 12, 3  # 选项上的「会改哪几条」：每条几个字，最多几条
_DIGITS = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5}
_BY_NUMBER = re.compile(r"(?:我)?(?:选|要|就|用|是)?(?:第)?([1-5一二两三四五])(?:个|项|号|种)?(?:吧|啊|呀|的|那个|这个)?")
_ONLY_LINK = re.compile(r"\s*https?://\S+\s*")
_ONLY_FILE = re.compile(r"\s*(?:~?/\S+|[A-Za-z]:\\\S+)\.\w{1,5}\s*")
_REFUSE = r"(?:不要|不用|不想|不能|别|不|甭|暂不|取消)(?:再|急着|现在|马上|直接|先|给我)?"
_OFF = re.compile(r"先不|不|别|算了|取消")  # 这一项本身就是「不做」
SITUATIONS = {"link": "只发来一个链接、没说要做什么", "file": "只发来一个本机文件、没说要做什么"}


PREVIEWS = ("rows", "cards", "table")  # 选项能带的排法示意图：一行一个 / 一行两个大图 / 表格（和 show 的 layout 一样）


SECRET_KINDS = ("账号", "密码", "验证码")  # 用户能在选项里填给助手的保密内容
MAX_QUESTIONS = 4        # 一次最多问几道题（和 Claude Code 的 AskUserQuestion 一样）
HEADER_MAX = 12          # 每道题顶上小标签几个字
QUESTION_MAX = 80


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
            if o.get("recommend") is True and not any(x.get("recommend") for x in out):
                one["recommend"] = True  # 明显更可能是用户要的才标；几项差不多就都不标
            if o.get("preview") in PREVIEWS:
                one["preview"] = o["preview"]  # 拿不准怎么排时让用户挑：页面在这一项上画个排法小示意图
            if o.get("danger") is True:
                one["danger"] = True  # 删东西前确认的「删除」：页面画成红色
            if o.get("takeover") is True:
                one["takeover"] = True  # 「我来操作」：点了不当回答发出去，是把窗口交给用户（接管）
            kinds = [k for k in SECRET_KINDS if k in (o.get("secrets") or [])]
            if kinds:
                one["secrets"] = kinds  # 「告诉你账号、密码」：点了展开输入框，填的内容不当回答发出去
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
    if any(o.get("danger") for o in options):  # 删除确认：只认原样说出「删除」「算了」，「只删第二个」这种交给模型
        exact = [i for i, o in enumerate(options) if _norm(o["title"]) == said]
        return exact[0] if exact else None
    named = [i for i, o in enumerate(options) if _norm(o["title"]) and _norm(o["title"]) in said]
    refused = [i for i in named if re.search(_REFUSE + re.escape(_norm(options[i]["title"])), said)
               and not any(i != j and _norm(options[i]["title"]) in _norm(options[j]["title"]) for j in named)]
    if refused:  # 「不要发布」：说的是不做那一项，正好有一项是「先不发」就是它
        off = [i for i, o in enumerate(options) if i not in refused and _OFF.match(_norm(o["title"]))]
        return off[0] if len(off) == 1 and len(refused) == len(named) else None
    if len(named) == 1:
        return named[0]
    short = re.sub(r"^(?:我)?(?:选|要|就|用)?|(?:吧|啊|呀|的|就行|好了)+$", "", said)  # 「打开网页吧」→ 打开网页
    inside = [i for i, o in enumerate(options) if len(short) >= 2 and short in _norm(o["title"])]
    return inside[0] if len(inside) == 1 else None


def confirmed(reply: str, options: list[dict]) -> int | None:
    """往外发、收不回的那种问题用：只认序号、按钮上的字、明说不要；带了别的话（「发布，标题改一下」）→ None。"""
    at = pick(reply, options)
    if at is None or by_number(reply) or _OFF.match(_norm(options[at]["title"])):
        return at
    bare = re.sub(r"^(?:我)?(?:选|要|就|用|好|行|可以|确认)?|(?:吧|啊|呀|了|就行|好了)+$", "", _norm(reply))
    return at if bare == _norm(options[at]["title"]) else None


def by_number(reply: str) -> bool:
    """回的只是个序号（「1」「选二」「第二个」）。"""
    return bool(_BY_NUMBER.fullmatch(_norm(reply)))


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


def recommends(options: list[dict]) -> int | None:
    """推荐的是第几项（从 0 数）：模型有把握才标；删东西前的确认（删除 / 算了）不推荐哪一边。没有 → None。"""
    if any(o.get("danger") for o in options):
        return None
    return next((i for i, o in enumerate(options) if o.get("recommend")), None)


def as_text(question: str, options: list[dict]) -> str:
    """没法画按钮的地方（飞书、钉钉、Telegram 这类聊天软件）：选项一项一行写出来，回序号就能选（pick 认得出来）。"""
    if not options:
        return question
    rec = recommends(options)
    lines = [f"{i}. {o['title']}" + ("（推荐）" if i - 1 == rec else "")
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

    def keys(self, situation: str) -> list[str]:
        """这种情况记着的几份：整道题的一份，加上一次问几道题时每道题各一份。"""
        if not situation:
            return []
        names = set(self.store.names())
        return [k for k in [situation, *sorted(n for n in names if n.startswith(f"{situation}，问「"))] if k in names]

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

    def held_all(self, situation: str, memory: Iterable[str]) -> str:
        """现在算数的偏好，几道题分开记的合成一句：「下载视频」或「问「怎么处理」：下载视频；问「下完以后」：只下载」。"""
        memory = list(memory)
        got = []
        for key in self.keys(situation):
            title = self.held(key, memory)
            if title:
                got.append(title if key == situation else f"{key[len(situation) + 1:]}：{title}")
        return "；".join(got)


class QuestionError(ValueError):
    """模型给的几道题写得不对：说清楚哪里不对，退回让它改。"""


def clean_questions(raw: object) -> list[dict]:
    """[{header, question, options, show_if?: {question: 第几题（从 0 数）, answer: 那题的选项名}}]。
    写得不对（选项不到两项、show_if 对不上前面的题）→ QuestionError。"""
    if not isinstance(raw, list):
        raise QuestionError("questions 是一个列表，每项 {header, question, options}")
    out: list[dict] = []
    for n, q in enumerate(raw, 1):
        if not isinstance(q, dict):
            raise QuestionError(f"第 {n} 题要写成 {{header, question, options}}")
        question = str(q.get("question") or "").strip()[:QUESTION_MAX]
        header = str(q.get("header") or "").strip()[:HEADER_MAX] or question[:HEADER_MAX]
        options = clean_options(q.get("options"))
        if not question or len(options) < 2:
            raise QuestionError(f"第 {n} 题要写 question，options 至少两项不一样的做法")
        one = {"header": header, "question": question, "options": options}
        cond = q.get("show_if")
        if cond:
            at = cond.get("question") if isinstance(cond, dict) else None
            at = at - 1 if isinstance(at, int) and not isinstance(at, bool) else -1
            if not 0 <= at < len(out):
                raise QuestionError(f"第 {n} 题的 show_if.question 要写前面某一题的序号（从 1 数）")
            names = [o["title"] for o in out[at]["options"]]
            answer = next((t for t in names if same(t, str(cond.get("answer") or ""))), "")
            if not answer:
                raise QuestionError(f"第 {n} 题的 show_if.answer 要写第 {at + 1} 题里的一个选项名：{'、'.join(names)}")
            one["show_if"] = {"question": at, "answer": answer}
        out.append(one)
    if len(out) > MAX_QUESTIONS:
        raise QuestionError(f"一次最多问 {MAX_QUESTIONS} 道题")
    if len({_norm(q["header"]) for q in out}) < len(out):
        raise QuestionError("每道题的 header 要不一样")
    return out


def active(questions: list[dict], picks: list[int | None]) -> list[bool]:
    """按已经选的，哪几道题要问：带 show_if 的，前面那题选的正是那项才问。"""
    shown: list[bool] = []
    for q in questions:
        cond = q.get("show_if")
        if not cond:
            shown.append(True)
            continue
        at = cond["question"]
        got = picks[at] if at < len(picks) else None
        shown.append(shown[at] and got is not None and same(questions[at]["options"][got]["title"], cond["answer"]))
    return shown


_PARTS = re.compile(r"\s*[·;；,，、/\n]\s*|\s+")


def pick_many(reply: str, questions: list[dict]) -> list[int | None]:
    """几道题的回答：页面提交的是「下载视频 · 下载并分析」，打字的可能是「1 2」「下载，只下载」。
    按题的顺序一段对一题（序号或名字），对不上的那段再看是不是说出了这题的某一项。要问的题对不上 → None。"""
    # 页面提交的用「 · 」连（选项名里可能有空格、顿号），打字的再按标点、空格拆
    parts = [p.strip() for p in (reply.split(" · ") if " · " in reply else _PARTS.split(reply.strip())) if p.strip()]
    picks: list[int | None] = [None] * len(questions)
    used = 0
    for i, q in enumerate(questions):
        if not active(questions, picks)[i]:
            continue
        got = pick(parts[used], q["options"]) if used < len(parts) else None
        if got is not None:
            used += 1
        else:
            named = [k for k, o in enumerate(q["options"]) if _norm(o["title"]) in _norm(reply)]
            got = named[0] if len(named) == 1 else None
        picks[i] = got
    return picks


def answers_all(reply: str, questions: list[dict]) -> bool:
    """要问的每道题都对上了一项（页面提交的、「1 2」这种）：一看就是回答。"""
    picks = pick_many(reply, questions)
    return all(k is not None for k, on in zip(picks, active(questions, picks), strict=True) if on)


def answer_text(questions: list[dict], picks: list[int | None]) -> str:
    """交给模型的回答：「怎么处理：下载视频；下完以后：下载并分析」（用不着的题不写）。一题都没对上 → 空。"""
    shown = active(questions, picks)
    lines = [f"{q['header']}：{q['options'][k]['title']}" for q, k, on in zip(questions, picks, shown, strict=True)
             if on and k is not None]
    return "；".join(lines)


def questions_text(intro: str, questions: list[dict]) -> str:
    """没法画表单的地方（飞书、钉钉这类聊天软件）：一题一段，按顺序回序号就行（pick_many 认得出来）。"""
    out = [intro] if intro else []
    for n, q in enumerate(questions, 1):
        cond = q.get("show_if")
        head = f"{n}. {q['question']}" + (f"（第 {cond['question'] + 1} 题选了「{cond['answer']}」才答）" if cond else "")
        rec = recommends(q["options"])
        out += [head, *(f"   {k}) {o['title']}" + ("（推荐）" if k - 1 == rec else "")
                        for k, o in enumerate(q["options"], 1))]
    out.append("按顺序回序号就行，比如「1 2」；直接说也可以")
    return "\n".join(out)


def question_key(situation: str, header: str) -> str:
    """几道题一起问时，每道题分开记偏好：情况名 + 这道题。"""
    return f"{situation}，问「{header}」" if situation and header else situation


def habit_line(situation: str, title: str) -> str:
    """记进记忆里的那一句（模型以后看得到，人格页 › 记忆里也看得到）。"""
    return f"{situation}时：用户要「{title}」"
