"""规划：问模型下一步做什么，并检查它的回答能不能执行。

提示词教模型该怎么做（engine/prompts/planner.md），但不能只靠它自觉：
「先找再建」「只能点画面上有的」「变量要填全」「模型写的内容不能直接发」都在 check 里拦，模型不听话也做不了。
这里只决定「做什么」，不碰鼠标键盘；真正操作的是流程层。
"""

from __future__ import annotations

import json

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.planner.checks import (  # noqa: F401
    ALL,
    APP_DO_MORE,
    ASKED,
    ASKED_MIN,
    ASKED_SAME,
    BLOCKED_KEYS,
    CHANGE,
    CJK,
    CLAIMED,
    CN_DIGITS,
    CN_NUM,
    DOING,
    ENDLESS,
    ENTER,
    FETCH_MAX,
    FETCHED,
    FOLDED,
    GOAL_MAX,
    KEY_NAMES,
    LINK,
    LIST_ALL,
    LISTED,
    MAX_UNSURE_SENDS,
    NEEDLESS,
    NOTE_MAX,
    OFFER_LOOKUP,
    OP_WORDS,
    OPS,
    PART_FROM,
    PARTS_MAX,
    PAY_WORD,
    PLACEHOLDER,
    PRESS,
    QUALIFIED,
    READING,
    REPEAT_MAX,
    REPLY_MAX,
    RISKY,
    SCHEDULE_RULE,
    SCROLL_ENOUGH,
    SEARCH_MAX,
    SEARCHED,
    SECRET_DETAIL,
    SECRET_NAME,
    SELF,
    SEND_WORD,
    SHOW_NAMES,
    SHOWN,
    SHOWN_TEXT,
    SPOT_NAME,
    SUBMIT,
    SUM,
    TAKE_DETAIL,
    TAKE_TITLE,
    TAKE_WORDS,
    TELL_WORDS,
    TIMES,
    TOLD,
    UNDERWAY,
    UNSURE,
    UNSURE_Q,
    VAR,
    WEB,
    WHICH,
    ZOOM_MAX,
    ZOOMED,
    asked_times,
    blocked_key,
    check,
    context,
    decided,
    fraction,
    from_words,
    objective,
    plain_think,
    replayed_or_open,
    reply,
    squeeze,
    sum_from_said,
    times_done,
    tool_name,
)
from cyber_worker.engine.planner.conversation import Conversation, static_system
from cyber_worker.engine.planner.prompt import (  # noqa: F401
    BARE_INPUT,
    DATA_CLOSE,
    DATA_OPEN,
    PROMPT,
    as_data,
    clean,
    describe,
    only_input,
    screen_lines,
    system_prompt,
)
from cyber_worker.engine.planner.situation import (  # noqa: F401
    STRATEGY_MAX,
    Decision,
    Rejected,
    Situation,
    strategy,
)
from cyber_worker.engine.planner.tools import (  # noqa: F401
    APP_QUERIES,
    BATCH_TOOLS,
    DICT,
    GENERAL_TOOLS,
    JOB_TOOLS,
    LIST_LAYOUTS,
    LIST_MAX,
    LIST_PAGES,
    NAME,
    NAME_MAX,
    PARAMS,
    QUERIES_MAX,
    QUESTION_OPTION,
    QUESTIONS,
    SECRET_KINDS,
    SHOW_KINDS,
    SKILL_TOOLS,
    STEP_TOOLS,
    STR,
    SUGGEST,
    TOOLS,
    USE_SKILL,
    VIDEO_FIELDS,
    first_sentence,
    tool_specs,
)
from cyber_worker.engine.planner.tools.app import (  # noqa: F401
    app_do_args,
)
from cyber_worker.engine.planner.tools.control import (  # noqa: F401
    asked_before,
    not_read_through,
    offers_lookup,
    secret_kinds,
)
from cyber_worker.engine.planner.tools.screen import (  # noqa: F401
    check_not_again,
    check_open_failed_before,
    check_stroke,
    check_target_before_send,
    check_which_one,
    expand_repeat,
    not_a_program,
    rounds_wanted,
    same_target,
    unsure_send,
    visible_on_screen,
)
from cyber_worker.engine.planner.tools.web import (  # noqa: F401
    LIST_HEAD,
    canon,
    check_link_copied,
    escape_typo,
    known_text,
    listed_again,
    seen_link,
)
from cyber_worker.engine.ports.llm import LLM, Message


def step_name(args: dict) -> str:
    """模型给这一步的短名字（放大看「哪一块」、找「什么」）：去掉引号和结尾标点，太长截断；没给是空。"""
    text = " ".join(str(args.get("name") or "").split()).strip("「」“”\"'《》，,。.；;、：:！!？? ")
    return text[:NAME_MAX]


CARD_FIELDS = ("goal", "task_title", "parts", "part_done", "strategy")  # 每个工具都能带、写到卡片上的字段
DECISION_FIELDS = (*CARD_FIELDS, "deviates")  # 每个工具都能带的顶层字段（原生 tool calling 时混在 args 里）



def judge_outcome(llm: LLM, goal: str, answer: str) -> str:
    """回答算不算办成了：done / partial / not_possible；判不出来是 unknown。只有办成的才学。"""
    prompt = PROMPT.with_name("outcome_judge.md").read_text(encoding="utf-8")
    material = f"<request>\n{goal}\n</request>\n\n<reply>\n{answer}\n</reply>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=True)
    outcome = (raw or {}).get("outcome")
    return outcome if outcome in {"done", "partial", "not_possible"} else "unknown"


def classify_app(llm: LLM, app: str, task: str, categories: dict[str, str]) -> str:
    """没见过的程序属于哪一类：只问一次，调用方存下来。categories：英文名 → 一句说明。看不出来返回空。"""
    prompt = PROMPT.with_name("classify_app.md").read_text(encoding="utf-8").format(
        categories="\n".join(f"- {k}：{v}" for k, v in categories.items()))
    raw = ask_json(llm, [Message("system", prompt), Message("user", f"<app>{app}</app>\n<request>{task}</request>")],
                   temperature=0, think=False)
    got = str((raw or {}).get("category", ""))
    return got if got in categories else ""


def tidy_steps(llm: LLM, goal: str, labels: list[str], log: tuple[str, ...]) -> list[int] | None:
    """录下的步骤里哪些值得存（序号从 1 开始）。回答不合格返回 None：判断不了就不存，错的步骤不能进流程。"""
    prompt = PROMPT.with_name("flow_tidy.md").read_text(encoding="utf-8")
    numbered = "\n".join(f"{i}. {label}" for i, label in enumerate(labels, 1))
    material = f"<request>\n{goal}\n</request>\n\n<log>\n{'；'.join(log)}\n</log>\n\n<steps>\n{numbered}\n</steps>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=True)
    keep = (raw or {}).get("keep")
    if not isinstance(keep, list) or any(type(i) is not int or not 1 <= i <= len(labels) for i in keep):
        return None
    return sorted(set(keep))


def _choosing(s: Situation) -> bool:
    """有下载在等用户挑视频（这时可以 app_do video.pick 照用户说的挑）。"""
    return any("等用户在卡片上勾选" in j for j in s.jobs or ())


def _ask(llm: LLM, messages: list[Message], s: Situation, **kw) -> dict | None:
    """优先用原生 tool calling（结构化，不会写错格式）；服务不支持或没调工具，就退回让模型写 JSON。"""
    chat_tool = getattr(llm, "chat_tool", None)
    if chat_tool is not None:
        got = chat_tool(messages, tool_specs(s), **kw)
        if got is not None:
            name, args = got
            args = dict(args)
            return {"think": str(args.pop("think", "")), "note": args.pop("note", ""), "reply": args.pop("reply", ""),
                    **{k: args.pop(k) for k in DECISION_FIELDS if k in args}, "tool": name, "args": args}
    return ask_json(llm, messages, **kw)


def warm(llm: LLM, s: Situation) -> bool:
    """预热模型服务的前缀缓存：每一步都一样的那一大段（工具定义 + 通用提示词 + 技能目录）先送一遍、只要一个字，
    工作室刚启动后的第一件事就不用先等它读两万多字（实测重启后第一步常要想 60 秒以上）。服务不支持就什么都不做。"""
    warm_up = getattr(llm, "warm", None)
    if warm_up is None:
        return False
    return bool(warm_up([Message("system", static_system(s)), Message("user", WARM_ASK)], tool_specs(s)))


WARM_ASK = "（预热，不用回答）"
UNREADABLE = "上一次的回答程序读不懂：只调一个工具（或者只回一个 JSON 对象），不要别的字。"
SLOW_TIMES = 2  # 同一件事里想超时这么多次，后面的步骤就不再等它想


def hurried(s: Situation, timeouts: int) -> bool:
    """这一步要不要一上来就催（不写思考过程）。同一件事里已经想超时过几次，再照常想只是每一步都白等到超时、
    再催一遍拿到同样的回答。只在错了能重来的地方这样做；错不起的（发消息、付钱）照样想清楚。"""
    return s.tolerant and timeouts >= SLOW_TIMES


def plan(llm: LLM, s: Situation, *, retries: int = 2, why: list[str] | None = None, hurry: bool = False,
         convo: Conversation | None = None) -> Decision | None:
    """问下一步。不合规矩就把原因告诉模型再问；还不行返回 None：没有结论就是不动手。
    why：传一个列表进来，每次被拦下的原因都记在里面，好告诉用户卡在哪。
    convo：这件事的消息历史（只往后追加，本地模型服务的缓存才用得上）；不给就每次整条拼（评测用）。"""
    messages = convo.prompt(s) if convo is not None else [Message("system", system_prompt(s)), Message("user", describe(s))]

    def add(*more: Message) -> list[Message]:
        if convo is not None:
            for m in more:
                convo.add(m)
            return list(convo.messages)
        return [*messages, *more]

    if hurry:  # 刚才想太久没想完：温度 0 原样再问还是一样久
        messages = add(Message("user", "这一步不要想太久：看当前画面，直接决定。"))
    unreadable = False
    for attempt in range(retries + 1):
        # 全程思考：关了会错，开关来回切一次还要多等约 6 秒
        # 错了能重来的（游戏、小工具）不写思考过程，快得多；错不起的地方照常想
        # 回合制的（数独、棋）例外：不想就下会顾不上对方的威胁、来回撤步
        # 催过的换成直接写 JSON：工具调用的格式偶尔会原地打转
        # 错了能重来的（游戏）已经想超时一次、被掐断的这一步：不再想，凭当前画面先走一步（用户同意的，2026-11-07）；
        # 下一步照常想。错不起的地方（发消息、付钱这类）照样要想清楚
        think = (not s.tolerant or s.turn_based) and not (hurry and s.tolerant)
        raw = (ask_json(llm, messages, temperature=0.3, think=think) if hurry
               else _ask(llm, messages, s, temperature=0, think=think))
        if raw is None:  # 回的东西读不懂（没调工具、JSON 写坏了）：提醒一句格式再问一次，还不行才放弃
            if unreadable:
                return None
            unreadable = True
            messages = add(Message("user", UNREADABLE))
            raw = (ask_json(llm, messages, temperature=0.3, think=think) if hurry
                   else _ask(llm, messages, s, temperature=0, think=think))
            if raw is None:
                return None
        try:
            decided = check(raw, s)
        except Rejected as e:
            if why is not None:
                why.append(str(e))
            if convo is not None:
                convo.refused(raw, str(e))
                messages = list(convo.messages)
            if attempt == retries:
                return None
            if convo is None:
                said = json.dumps({"tool": raw.get("tool"), "args": raw.get("args")}, ensure_ascii=False)[:600]
                messages = [*messages, Message("assistant", said), Message("user", f"这个回答不能执行：{e}。重新决定。")]
            continue
        if convo is not None:
            convo.answered(raw)
        return decided
    return None
