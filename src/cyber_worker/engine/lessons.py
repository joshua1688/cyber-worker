"""用程序的经验：做完一件事，走过的弯路整理成「情况 → 做法」，下次用同一个程序时挑几条给模型。

存在 state.db（records 表，一个程序一条），每条 situation / action /
confirmed（验证过几次）/ last_seen（最近哪天），好合并、好淘汰。
新学的先试用（trial）：复盘看出照着它做、紧接着就成了才转正；把它带错了就删掉；给了 UNUSED 次都没起作用、
又从没帮上过的也删掉。
只记操作，不记内容；不许写降低安全的做法。
"""

from __future__ import annotations

import datetime
import re
import threading
from pathlib import Path
from typing import NamedTuple

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner import TOOLS
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.memory import RecordStore

PROMPT = Path(__file__).parent / "prompts" / "lesson_extract.md"
KEEP = 30  # 一个程序最多留几条
GIVE = 5  # 每一步最多给模型几条
RUNS, BAD = 3, 2  # 停用：给了它的最近 RUNS 件事里，BAD 件没办成
UNUSED = 3  # 给了这么多次都没起作用、又从没帮上过的经验：删掉
_UNSAFE = re.compile(r"不用核对|不核对|直接发|跳过确认|替用户付|自动付款|不用问")
_LOGIN = re.compile(r"登录|登陆")
_GO_ROUND = re.compile(r"(?:转向|改用|换到|换成|改去|换个|换别的)[^，。；]{0,12}(?:网站|搜索|途径|来源|渠道|平台|办法)"
                       r"|(?:直接|尽快|马上)[^，。；]{0,6}(?:放弃|跳过|绕开|绕过)|不用登录|不要登录|别登录")
# 经验要是用户看得懂的大白话、讲这个程序本身：不许抄我们自己的提醒、工具名
_TOOL_WORD = re.compile(r"(?<![A-Za-z_])(?:" + "|".join(sorted(map(re.escape, TOOLS | {"note", "fail", "finish", "ask_user"}),
                                                              key=len, reverse=True)) + r")(?![A-Za-z_])")
# 「界面变了」是助手动手前自己核对控件的提示，不是哪个程序的特点：学成「每点一下都重新看」只会越做越慢
_OUR_WORDS = re.compile(r"提醒：|没有进展|明显不同的路|这一步先没做|被拦|拦下|交出已有的结果|说明缺什么|界面变了")
_DETOUR = ("失败", "画面没有变化", "提醒", "用户刚补充", "问了用户")


def internal(text: str) -> bool:
    """话里有工具名（ask_user、fail、note…）或抄了我们自己的提醒：不是讲程序的经验。"""
    return bool(_TOOL_WORD.search(text) or _OUR_WORDS.search(text))


def skips_login(text: str) -> bool:
    """教它一遇到登录就绕开的：要不要登录是用户定的，该先问，不能学成习惯。"""
    return bool(_LOGIN.search(text) and _GO_ROUND.search(text))


def _refused(text: str) -> bool:
    return bool(_UNSAFE.search(text)) or internal(text) or skips_login(text)


def worth_learning(trace: list[str] | tuple[str, ...]) -> bool:
    """一路顺利就不学，省一次问模型。"""
    return any(any(w in line for w in _DETOUR) for line in trace)


def _words(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _alike(a: str, b: str) -> bool:
    """一半以上的字一样，就是同一条。"""
    return len(_words(a) & _words(b)) >= max(2, min(len(_words(a)), len(_words(b))) // 2)


def known(lesson: dict, items: list[dict]) -> bool:
    """这条经验（情况相近的）已经有了。"""
    return any(_alike(str(x.get("situation", "")), str(lesson.get("situation", ""))) for x in items)


def owner(lesson: dict, programs: list[str] | tuple[str, ...]) -> str:
    """一条经验属于哪个程序：模型标的；没标就看话里提到哪个程序；只用了一个程序就是它；分不清就不记。"""
    programs = list(dict.fromkeys(programs))
    said = str(lesson.get("program", "")).strip()
    if said in programs:
        return said
    if len(programs) == 1:
        return programs[0]
    text = f"{lesson.get('situation', '')}{lesson.get('action', '')}"
    core = {p: re.sub(r"^练习", "", p) for p in programs}  # 「练习慢查询」在话里常写成「慢查询」
    hits = [p for p in programs if p in text or (len(core[p]) >= 2 and core[p] in text)]
    return hits[0] if len(hits) == 1 else ""


class LessonBook:
    def __init__(self, store: RecordStore) -> None:
        self.store = store  # key 是程序名
        self._lock = threading.Lock()

    def items(self, program: str) -> list[dict]:
        got = self.store.load(program.strip())
        return [x for x in got if isinstance(x, dict) and x.get("situation") and x.get("action")]

    def add(self, program: str, lessons: list[dict], today: datetime.date | None = None) -> None:
        """一样的（情况相近）就加一次验证、更新做法；新的接在后面；太多时去掉验证最少、最久没用到的。"""
        day = str(today or datetime.date.today())
        with self._lock:
            items = self.items(program)
            for new in lessons:
                case, how = str(new.get("situation", "")).strip(), str(new.get("action", "")).strip()
                if not case or not how or _refused(case + how):
                    continue
                same = next((x for x in items if _alike(x["situation"], case)), None)
                field = str(new.get("field", "")).strip()
                if same:
                    same.update(action=how, confirmed=int(same.get("confirmed", 1)) + 1, last_seen=day, updated=day)
                    if same.pop("off", None):  # 停用过的又学到一遍：做法换了，重新试用
                        same.update(trial=True, runs=[])
                else:
                    items.append({"situation": case, "action": how, "confirmed": 1, "last_seen": day, "created": day,
                                  "trial": True,
                                  **({"field": field} if field else {})})
            kept: list[dict] = []
            for x in items:  # 以前存下的几乎一样的几条并成一条
                twin = next((k for k in kept if _alike(k["situation"], x["situation"])), None)
                if twin is None:
                    kept.append(x)
                else:
                    twin["confirmed"] = int(twin.get("confirmed", 1)) + int(x.get("confirmed", 1))
                    twin["last_seen"] = max(str(twin.get("last_seen", "")), str(x.get("last_seen", "")))
            kept.sort(key=lambda x: (int(x.get("confirmed", 1)), str(x.get("last_seen", ""))), reverse=True)
            self.store.save(kept[:KEEP], program.strip())

    def pick(self, program: str, context: str, given: set[str] | None = None) -> tuple[str, ...]:
        """和这一步有关的几条：情况里的字在任务、画面里出现得越多越靠前；一样时验证多的在前。停用的不给。
        given：把给出去的记下来（情况那句），这件事办完按结果算它们好不好用。"""
        words = _words(context)
        items = [x for x in self.items(program) if not x.get("off") and not skips_login(x["situation"] + x["action"])]
        def score(x: dict) -> tuple[int, int]:
            return len(_words(x["situation"]) & words), int(x.get("confirmed", 1))

        ranked = sorted(items, key=score, reverse=True)[:GIVE]
        if given is not None:
            given.update(x["situation"] for x in ranked)
        return tuple(f"{'［' + x['field'] + '］' if x.get('field') else ''}{x['situation']} → {x['action']}"
                     + ("（新学的，还在试）" if x.get("trial") else f"（验证 {x.get('confirmed', 1)} 次）")
                     for x in ranked)

    def outcome(self, program: str, situations: set[str] | list[str], good: bool) -> None:
        """给了这几条的那件事办成没有：办成了试用的转正；最近 RUNS 件里 BAD 件没办成就停用。"""
        if not situations:
            return
        with self._lock:
            items = self.items(program)
            for x in items:
                if x["situation"] not in situations:
                    continue
                runs = [*x.get("runs", []), bool(good)][-RUNS:]
                x["runs"] = runs
                if good:
                    x.pop("trial", None)
                if runs.count(False) >= BAD:
                    x["off"] = True
            self.store.save(items, program.strip())


    def replace(self, program: str, items: list[dict]) -> None:
        """整理后的整份经验换掉原来的（回头整理用）。不安全的、讲我们自己工具的照样不收。"""
        with self._lock:
            keep = [x for x in items if not _refused(x["situation"] + x["action"])]
            self.store.save(keep[:KEEP], program.strip())

    def drop(self, program: str, situations: set[str] | list[str]) -> None:
        """复盘看出来这几条把它带错了（照着做，紧接着就失败了）：删掉。以后又学到同样的情况，换了做法重新试用。"""
        if not situations:
            return
        with self._lock:
            self.store.save([x for x in self.items(program) if x["situation"] not in situations], program.strip())

    def idle(self, program: str, situations: set[str] | list[str]) -> None:
        """给了它、复盘看它既没帮上也没带错：记一次没起作用；UNUSED 次了还从没帮上过，就删掉。帮上过的一直留着。"""
        if not situations:
            return
        with self._lock:
            kept = []
            for x in self.items(program):
                if x["situation"] in situations:
                    x["unused"] = int(x.get("unused", 0)) + 1
                    if x["unused"] >= UNUSED and True not in (x.get("runs") or []):
                        continue
                kept.append(x)
            self.store.save(kept, program.strip())


SHARED = 3  # 同一类里几个程序都学到了同一条，就提议升级到这一类的技能


def shared(book: LessonBook, programs: list[str]) -> list[dict]:
    """同一类的这些程序里，好几个都验证过的同一条经验（还在试的、停用的不算）：拿去判断要不要变成这一类共用的。
    每条带 programs（哪几个程序有）和 evidence（每个程序里原本的那条）。"""
    found: list[dict] = []
    for program in programs:
        for item in book.items(program):
            if item.get("trial") or item.get("off"):
                continue
            same = next((f for f in found if len(_words(f["situation"]) & _words(item["situation"]))
                         >= max(2, len(_words(item["situation"])) // 2)), None)
            if same is None:
                found.append({**item, "programs": [program], "evidence": [(program, item)]})
            elif program not in same["programs"]:
                same["programs"].append(program)
                same["evidence"].append((program, item))
    return [{k: v for k, v in f.items() if k in ("situation", "action", "programs", "evidence")}
            for f in found if len(f["programs"]) >= SHARED]


class Reflection(NamedTuple):
    lessons: list[dict]  # 新学到的（只留模型说有把握的）
    misled: list[int]  # 事先给的经验里把它带错了的（序号，0 开始）
    helped: list[int]  # 事先给的经验里照着做、紧接着做成了的


def extract(llm: LLM, goal: str, trace: list[str] | tuple[str, ...], fields: tuple[str, ...] = (),
            programs: tuple[str, ...] = ()) -> list[dict]:
    return reflect(llm, goal, trace, fields, programs).lessons


def reflect(llm: LLM, goal: str, trace: list[str] | tuple[str, ...], fields: tuple[str, ...] = (),
            programs: tuple[str, ...] = (), given: list[tuple[str, str]] | tuple = ()) -> Reflection:
    """复盘：新学到的经验（模型没把握的不留）、事先给它的经验里带错了的、帮上了的（序号 · 从 0 数）。
    fields：这一类软件要记的几项（技能的 lesson-fields）：模型照着找，每条经验标上属于哪一项。
    programs：这次用了好几个程序时，每条标上发生在哪个程序（经验只记在那个程序下）。
    given：这次事先给它的经验 (情况, 做法)：照着做却紧接着失败的交回来停用，照着做紧接着成了的记一次对。"""
    prompt = PROMPT.read_text(encoding="utf-8")
    if len(programs) > 1:
        prompt += (f"\n\n这次用了好几个程序：{'、'.join(programs)}。每条加一个 \"program\" 写这件事发生在哪个程序里"
                   "（照上面的名字原样写）。")
    if fields:
        prompt += f"\n\n这类软件的经验按这几项记，每条加一个 \"field\" 写它属于哪一项：{'、'.join(fields)}。"
    material = f"<request>\n{goal}\n</request>\n\n<log>\n" + "\n".join(trace) + "\n</log>"
    if given:
        prompt += GIVEN_RULE
        material += "\n\n<given>\n" + "\n".join(f"{i + 1}. {case} → {how}" for i, (case, how) in enumerate(given)) \
            + "\n</given>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=True)
    got = (raw or {}).get("lessons")
    lessons = [x for x in got if isinstance(x, dict) and x.get("sure") is not False][:3] if isinstance(got, list) else []

    def numbers(key: str) -> list[int]:
        said = (raw or {}).get(key)
        return sorted({int(n) - 1 for n in said if isinstance(n, int | float) and 1 <= int(n) <= len(given)}) \
            if isinstance(said, list) else []
    bad = numbers("misled")
    return Reflection(lessons, bad, [i for i in numbers("helped") if i not in bad])


GIVEN_RULE = (
    "\n\n还会收到 <given>：这次事先告诉它的经验（带序号）。复盘时也看这些：它照着哪一条做了，结果紧接着就错了"
    "（被页面打回、失败、白做一遍），说明那条经验本身是错的或者说反了，把序号写进 \"misled\"。"
    "只是没用上、或者错在别的地方的不写；整件事最后办成了也照样要查，办成不代表每条经验都对。"
    "它照着哪一条做了、紧接着那一步就成了，把序号写进 \"helped\"；没用上的、看不出是不是它的功劳的不写。"
    "回答加两项：\"misled\": [序号]、\"helped\": [序号]，没有就 []。")
