"""助手的经验怎么学、怎么验、怎么整理（engine/lessons + engine/lesson_review 接到工作室）：
- 一件事做完复盘：只留模型有把握的新经验；事先给它的经验，照着做紧接着成了记一次对，带错了删掉，
  几次都没起作用的也删（不按整件事成没成算）；
- 一个程序攒够几次新记录：把它的全部经验和最近几次的执行记录一起回头整理；
- 好几个同类程序都验证过的同一条：模型判断要不要变成这一类共用的，拿不准等你空闲时在聊天里问一句。"""

from __future__ import annotations

import json
from collections.abc import Callable

from cyber_worker.adapters.skill_store import SkillStore
from cyber_worker.engine.lesson_review import promote, review
from cyber_worker.engine.lessons import LessonBook, shared, worth_learning
from cyber_worker.engine.lessons import known as lesson_known
from cyber_worker.engine.lessons import owner as lesson_owner
from cyber_worker.engine.lessons import reflect as reflect_lessons
from cyber_worker.engine.links import site_of
from cyber_worker.engine.memory import InMemoryStore
from cyber_worker.engine.ports.llm import LLMCancelled, LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.infra.llm.gate import yielding

CATEGORY = "@"  # 经验存储里，大类的经验用「@大类名」做键，和具体程序分开
REVIEW_KEEP = 8  # 等着复盘的事最多留几件（复盘在后台、空闲时才做）
REVIEW_EVERY = 3  # 一个程序每攒几次新记录回头整理一次
REVIEW_RUNS = 5  # 回头整理时看最近几次记录
_FAILED = (LLMUnavailable, LLMError, LLMTooLong)


def opened(record: dict) -> set[str]:
    """一次执行记录里打开过的程序 / 网站。"""
    return {site_of(d[3:]) for a in record.get("asks") or [] if isinstance(a, dict)
            for d in a.get("did") or [] if isinstance(d, str) and d.startswith("打开 ") and "失败" not in d}


def recent_runs(folder, program: str, n: int = REVIEW_RUNS) -> list[dict]:
    """runs/<天>.jsonl 里最近用过这个程序的 n 次（新的在后）。"""
    found: list[dict] = []
    for day in sorted(folder.glob("*.jsonl"), reverse=True):
        try:
            lines = day.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if program in opened(rec):
                found.append(rec)
                if len(found) >= n:
                    return found[::-1]
    return found[::-1]


def lesson_hooks(app, skills: SkillStore, api_state: dict) -> tuple[Callable, Callable]:
    """回 (lessons(goal, trace) 做完一件事复盘, used(run) 记下这件事给过哪些经验)。"""
    book = LessonBook(app.lesson_store or InMemoryStore())
    decided = app.proposal_store or InMemoryStore()  # 升级到大类的判断过的：键 = 大类，值 = [{situation, verdict}]
    since = api_state.setdefault("since_review", {})

    def tidy_up(program: str) -> None:
        since[program] = since.get(program, 0) + 1
        if since[program] < REVIEW_EVERY or len(book.items(program)) < 2:
            return
        since[program] = 0
        try:
            got = review(app.llm, program, book.items(program), recent_runs(app.config.paths.user_data / "runs", program))
        except LLMCancelled:  # 给新的事让路：下次复盘完就接着整理，不用再攒
            since[program] = REVIEW_EVERY
            return
        except _FAILED:
            return
        if got is not None:
            book.replace(program, got[0])

    def judged(cat: str, case: str, verdict: str) -> None:
        decided.save([*[x for x in decided.load(cat) if x.get("situation") != case],
                      {"situation": case, "verdict": verdict}], cat)

    def keep_shared(cat: str, case: str, how: str, n: int) -> None:
        key = CATEGORY + cat
        entry = {"situation": case, "action": how, "confirmed": n}
        if lesson_known(entry, book.items(key)):
            book.add(key, [entry])
        else:
            book.store.save([*book.items(key), entry], key)

    def share(names: tuple[str, ...], layers) -> None:
        """好几个同类程序都验证过的同一条：判断要不要变成这一类共用的。"""
        live = api_state.get("live")
        for cat in {e.key for e in layers.entries if e.group}:
            same_kind = [p for p in book.store.names()
                         if not p.startswith(CATEGORY) and cat in {e.key for e in skills.layers(p, (p,), {}).entries if e.group}]
            had = book.items(CATEGORY + cat)
            seen = decided.load(cat)
            for c in shared(book, same_kind):
                if lesson_known(c, had) or lesson_known(c, seen):
                    continue
                try:
                    got = promote(app.llm, skills.title_of(cat), c["evidence"])
                except _FAILED:
                    return
                if got is None:
                    continue
                verdict, case, how = got
                if verdict == "keep":
                    keep_shared(cat, case, how, len(c["programs"]))
                    judged(cat, c["situation"], "keep")
                elif verdict == "drop":
                    judged(cat, c["situation"], "drop")
                elif live is not None:
                    judged(cat, c["situation"], "asked")
                    title, n = skills.title_of(cat), len(c["programs"])

                    def picked(i: int, cat=cat, case=case, how=how, n=n, title=title, original=c["situation"]) -> str:
                        if i == 0:
                            keep_shared(cat, case, how, n)
                            judged(cat, original, "keep")
                            return f"好，以后{title}都这么做"
                        judged(cat, original, "drop")
                        return "好，只在原来那几个软件里这么做"
                    live.ask_aside(f"lesson:{cat}:{case}",
                                   f"我在 {n} 个{title}里都学到：{case} → {how}。要不要以后所有{title}都这么做？",
                                   [{"title": "都这么做", "detail": f"以后用别的{title}也照着做"},
                                    {"title": "不用", "detail": "只在学到它的那几个软件里这么做"}], picked)

    def lessons(goal: str, trace) -> None:
        reviewing = api_state.setdefault("reviewing", {})
        key = next((k for k in reversed(reviewing) if k == goal or k in goal), None)
        handed = reviewing.pop(key, {}) if key is not None else {}  # 这件事事先给过它的经验：复盘时一起查
        programs = {site_of(x[3:]) for x in trace if x.startswith("打开 ") and "失败" not in x}
        if not programs or not app.config.assistant.learn:
            return
        given = [(program, x["situation"], x["action"]) for program, cases in handed.items()
                 for x in book.items(program) if x["situation"] in cases]
        names = tuple(sorted(programs))
        layers = skills.layers(goal, names)
        if worth_learning(trace) or given:  # 一路顺利、也没给过经验：没什么可复盘的
            fields = next((e.lesson_fields for e in layers.entries if e.lesson_fields), ())
            try:
                with yielding():
                    got = reflect_lessons(app.llm, goal, trace, fields, names, [(c, a) for _, c, a in given])
            except LLMCancelled:  # 来了新的事：空下来再从头做，事先给过的经验放回去
                if key is not None:
                    reviewing[key] = handed
                raise
            except _FAILED:
                return  # 这次没整理上，不影响什么
            for i in got.misled:  # 照着做、紧接着就失败的经验：删掉
                book.drop(given[i][0], [given[i][1]])
            for i in got.helped:  # 照着做、紧接着就成了：记一次对（还在试的转正）
                book.outcome(given[i][0], [given[i][1]], True)
            for i, (program, case, _) in enumerate(given):  # 给了、既没帮上也没带错：记一次没起作用
                if i not in got.misled and i not in got.helped:
                    book.idle(program, [case])
            for program in names:  # 一条经验只记在发生它的那个程序下
                mine = [x for x in got.lessons if lesson_owner(x, names) == program]
                if mine:
                    book.add(program, mine)
        with yielding():  # 来了新的事就停在这里，下次复盘再整理
            for program in names:
                tidy_up(program)
            share(names, layers)

    def used(run: dict) -> None:
        """一件事做完：记下给过它哪些经验，留给事后复盘查（对不对由复盘看每一条，不按整件事成没成算）。"""
        given = api_state.get("given", {}).pop(run.get("text"), {})
        reviewing = api_state.setdefault("reviewing", {})
        reviewing[run.get("text") or ""] = given
        while len(reviewing) > REVIEW_KEEP:
            reviewing.pop(next(iter(reviewing)))

    return lessons, used
