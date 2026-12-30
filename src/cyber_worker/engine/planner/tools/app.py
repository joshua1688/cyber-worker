"""改软件自己的工具（app_query / app_do）的硬规矩：清单里有这一项、删除先问过、定时规则对得上。"""

from __future__ import annotations

from cyber_worker.engine import schedule as schedule_rule
from cyber_worker.engine.planner.app_actions import actions_of
from cyber_worker.engine.planner.checks import APP_DO_MORE, PLACEHOLDER, SCHEDULE_RULE, UNDERWAY, form, rule
from cyber_worker.engine.planner.situation import Rejected, Situation
from cyber_worker.engine.planner.tools import APP_QUERIES

# 公开出去（开播）：用户的话里明说了才直接做（安全清单，不是理解意思用的关键词）
PUBLIC_SAID = ("开播", "开直播", "开始直播", "推流", "播出去")


@form("app_do")
def _app_do_form(tool: str, args: dict, s: Situation) -> dict:
    if (answer := str(args.get("answer") or "").strip()) and (UNDERWAY.search(answer) or PLACEHOLDER.fullmatch(answer)):
        raise Rejected("app_do 的 answer 是这件事的最后回答：写改了什么；还要接着做就先不写 answer")
    return args


@rule("app_query")
def _app_query(tool: str, args: dict, s: Situation) -> dict:
    if args.get("what") not in APP_QUERIES:
        raise Rejected(f"app_query 的 what 只能是 {' / '.join(APP_QUERIES)}")
    return args


@rule("app_do")
def _app_do(tool: str, args: dict, s: Situation) -> dict:
    more = [x for x in args.get("more") or [] if isinstance(x, dict)][:APP_DO_MORE]  # 一次做好几项（删三个视频）
    return {**app_do_args(args, s), **{k: args[k] for k in ("answer",) if args.get(k)},  # 顺手写好的回答留着
            **({"more": [app_do_args(x, s) for x in more]} if more else {})}


def app_do_args(args: dict, s: Situation) -> dict:
    """软件操作：清单里有这一项；删除档要先问过用户（ask_user 问了、用户答了）；定时任务的规则和编号对得上。"""
    name = str(args.get("action") or "")
    known = {a.name: a.risk for a in actions_of(s)}
    if name not in known:
        raise Rejected(f"清单里没有「{name}」：能做的见「软件操作清单」，名字写全（类名.操作名）" if known
                       else "这里没有接软件操作")
    asked = any(x.startswith("问了用户") for x in s.done)
    if known[name] == "delete" and not asked:
        raise Rejected("这是删除：先用 ask_user 问用户（confirm 写要删的是什么），用户说删再做")
    if known[name] == "public" and not asked and not any(w in t for t in (s.task, *s.steers, *s.new_words) for w in PUBLIC_SAID):
        raise Rejected("这会把画面公开出去：用户没明说要开播，先用 ask_user 问一句")
    a = args.get("args") if isinstance(args.get("args"), dict) else {}
    if name.startswith("schedule."):
        rule = {k: a[k] for k in SCHEDULE_RULE if a.get(k) not in (None, "", [])}
        if rule:
            try:  # 新建的检查整条规则；改的只检查说了的几项能不能认（和旧规则合起来由调度器再查）
                if name == "schedule.add":
                    schedule_rule.check(**{SCHEDULE_RULE[k]: v for k, v in rule.items()})
                else:
                    for k, v in rule.items():
                        schedule_rule.check(**{SCHEDULE_RULE[k]: v, **({"at": "09:00"} if k in ("days", "monthday") else {}),
                                               **({"every": 60} if k == "between" else {})})
            except (ValueError, TypeError) as e:
                raise Rejected(f"定时规则不对：{e}") from e
        if name == "schedule.add":
            if not str(a.get("say", "")).strip():
                raise Rejected("新建定时任务要写 say：到点对你自己说的那句话，"
                               "写成用户会说的一句完整的事（「看一下家庭群有没有新消息」）")
            if not rule:
                raise Rejected("新建定时任务要写什么时候：every_minutes（每隔几分钟），或 at（几点，HH:MM），"
                               "或 once（只跑一次：哪天几点）")
        else:
            ids = {i for i, _ in s.schedules}
            try:
                job = int(a.get("id"))
            except (TypeError, ValueError):
                job = None
            if job not in ids:
                raise Rejected("要改的定时任务写它的编号 id（看「已有的定时任务」那一段）" if ids
                               else "现在还没有定时任务，要新建用 schedule.add")
            a = {**a, "id": job}
    return {"action": name, "args": a}
