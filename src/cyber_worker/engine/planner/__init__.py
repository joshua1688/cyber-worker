"""规划：问模型下一步做什么，并检查它的回答能不能执行。

提示词教模型该怎么做（engine/prompts/planner.md），但不能只靠它自觉：
「先找再建」「只能点画面上有的」「变量要填全」「模型写的内容不能直接发」都在 check 里拦，模型不听话也做不了。
这里只决定「做什么」，不碰鼠标键盘；真正操作的是执行层。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from cyber_worker.engine.llm import ask_json, call_args
from cyber_worker.engine.planner import draft_edits
from cyber_worker.engine.planner.checks import (  # noqa: F401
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
    claims_change,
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
from cyber_worker.engine.planner.conversation import DECISION_KEYS, Conversation, static_system
from cyber_worker.engine.planner.prompt import (  # noqa: F401
    BARE_INPUT,
    CAREFUL,
    DATA_CLOSE,
    DATA_OPEN,
    DO_NOW,
    PROMPT,
    READ_AS,
    SAID_FIRST,
    as_data,
    clean,
    describe,
    look_first,
    not_begun,
    only_input,
    screen_lines,
    system_prompt,
)
from cyber_worker.engine.planner.situation import (  # noqa: F401
    STRATEGY_MAX,
    BadShape,
    Decision,
    NoReply,
    NotReadThrough,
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
    TOOLS,
    USE_SKILL,
    VIDEO_FIELDS,
    first_sentence,
    tool_specs,
    traits,
    unwrapped,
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
from cyber_worker.engine.ports.llm import LLM, LLMTooLong, Message
from cyber_worker.engine.quote_marks import closed, unquoted
from cyber_worker.engine.ranking import SETTLED


def step_name(args: dict) -> str:
    """模型给这一步的短名字（放大看「哪一块」、找「什么」）：去掉引号和结尾标点，太长截断；没给是空。"""
    text = unquoted(" ".join(str(args.get("name") or "").split()), "，,。.；;、：:！!？? ")
    return closed(text[:NAME_MAX])


CARD_FIELDS = ("goal", "task_title", "parts", "part_done", "strategy")  # 每个工具都能带、写到卡片上的字段
DECISION_FIELDS = (*CARD_FIELDS, "deviates", "facts")  # 每个工具都能带的顶层字段（原生 tool calling 时混在 args 里）



def judge_outcome(llm: LLM, goal: str, answer: str, think: bool = True) -> str:
    """回答算不算办成了：done / partial / not_possible；判不出来是 unknown。只有办成的才学。
    think=False 一两秒就有结果，「没办成」照样认得出，只是 partial 判得松紧不定：只看是不是 not_possible 时用。"""
    prompt = PROMPT.with_name("outcome_judge.md").read_text(encoding="utf-8")
    material = f"<request>\n{goal}\n</request>\n\n<reply>\n{answer}\n</reply>"
    raw = ask_json(llm, [Message("system", prompt), Message("user", material)], temperature=0, think=think)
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
    """录下的步骤里哪些值得存（序号从 1 开始）。回答不合格返回 None：判断不了就不存，错的步骤不能进工作流。"""
    prompt = PROMPT.with_name("workflow_tidy.md").read_text(encoding="utf-8")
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
        # 不限想多长的只有回合制游戏：上网、办公也「可以慢慢来」，不限的话常常把整篇回答在脑子里抄好几遍，想到超时
        deep = s.turn_based and s.tolerant
        got = chat_tool(messages, tool_specs(s), **kw, **({"deep": True} if deep else {}))
        if got is not None:
            name, args = got
            args = dict(args)
            return {"think": str(args.pop("think", "")), "note": args.pop("note", ""), "reply": args.pop("reply", ""),
                    **{k: args.pop(k) for k in DECISION_FIELDS if k in args}, "tool": name, "args": args}
    return ask_json(llm, messages, tell_errors=True, **kw)


def warm(llm: LLM, s: Situation, wanted: Callable[[], bool] = lambda: True, eager: bool = False) -> bool:
    """预热模型服务的前缀缓存：每一步都一样的那一大段（工具定义 + 通用提示词 + 技能目录）先送一遍、只要一个字，
    工作室刚启动后的第一件事就不用先等它读两万多字（实测重启后第一步常要想 60 秒以上）。服务不支持就什么都不做。
    wanted：每次要问之前看一眼还要不要（有事在做就算了，做完会再来一次）。eager：一件事刚交差，马上预热、只试一次。"""
    warm_up = getattr(llm, "warm", None)
    if warm_up is None:
        return False
    return bool(warm_up([Message("system", static_system(s)), Message("user", WARM_ASK)], tool_specs(s), wanted, eager))


WARM_ASK = "（预热，不用回答）"
UNREADABLE = "上一次的回答程序读不懂：只调一个工具（或者只回一个 JSON 对象），不要别的字。"
THOUGHT_SO_FAR = ("你刚才想了很久，想到了下面这些（开头可能缺一截）。别从头再想，也别照抄过程：接着它往下，"
                  "材料够了就直接给完整的结果\n<<<想到一半的\n{}\n>>>")
BRISK_SECONDS = 120.0  # 不想、直接写一份完整的回答，最多写多久
SLOW_TIMES = 2  # 同一件事里想超时这么多次，后面的步骤就不再等它想


def thinks_first(s: Situation) -> bool:
    """这一步要不要先想。错了能重来的不想（回合制的例外）；要凭据的事第一步只是去搜，也不想：
    一想就把整篇答案凭记忆编出来了，常常想到超时。"""
    if not_begun(s) and look_first(s.task, s.done):
        return False
    return not s.tolerant or s.turn_based


ANSWER_GIVEN = (SETTLED, "照程序排的改", "照原文逐条改对")  # 上一步的结果里有这些话：答案程序已经摆好了，照着写就行


def answer_ready(s: Situation) -> bool:
    """要写的答案程序已经排好、指明了：这一步不用再想，想也是把那几十条重抄一遍。"""
    return bool(s.done) and any(x in s.done[-1] for x in ANSWER_GIVEN)


def hurried(s: Situation, timeouts: int) -> bool:
    """这一步要不要一上来就催（不写思考过程）。同一件事里已经想超时过几次，再照常想只是每一步都白等到超时、
    再催一遍拿到同样的回答。只在错了能重来的地方这样做；错不起的（发消息、付钱）照样想清楚。"""
    return s.tolerant and timeouts >= SLOW_TIMES


LOOPED = ("你刚才写到一半，开始来回重复同样的内容，程序停下了。停下之前写好的在下面：能用的接着用，补完剩下的，"
          "重新交一份完整的。每一条都要和别的不一样；想好了再写，犹豫、改主意的话不要写进去；实在凑不够就照实说只有几条"
          "\n<<<写好的\n{}\n>>>")
ONE_STEP = "这次不要用 steps：只做第一步，直接调那一步的工具，剩下的下一次再做"  # 格式连着写坏两次


def _shaped(raw: dict) -> dict:
    """参数写在 args 外面、args 写成一串的：放回 args 里，检查和消息历史里都看得到它写了什么。"""
    card = {k: v for k, v in raw.items() if k in ("tool", *DECISION_KEYS)}
    return unwrapped({**card, "args": call_args({k: v for k, v in raw.items() if k not in DECISION_KEYS})})


REPEATED = "你又给了同样通不过的做法，这个做法先放下：换一个工具，或者换一个目标"
LAST_CHANCE = ("已经连着退回 {n} 次。这次别再试前面的做法，只从这几样里选：换一个明显不同、现在就能做的动作；"
               "用 ask_user 告诉用户卡在哪、给两三个选项；或者用 fail 照实说做成了什么、卡在哪")
_VARYING = re.compile(r"「[^」]*」|\d+")


def _reason_kind(e: Rejected) -> str:
    """退回原因的种类：去掉里面的名字和数字，同一条规矩拦下的算同一种。"""
    return _VARYING.sub("", str(e))


NOT_READ_TIMES = 2  # 为「没读到底」退回这么多次还是同样的回答：放行，不让整件事白做


def _as_far_as_read(raw: dict, s: Situation) -> Decision | None:
    """没读到底也交差（回答里写明只看了一部分）；别的规矩还是不合就返回 None。"""
    try:
        return check(raw, replace(s, read_enough=True))
    except Rejected:
        return None


def plan(llm: LLM, s: Situation, *, retries: int = 2, why: list[str] | None = None, hurry: bool = False, plain: bool = False,
         brisk: bool = False, thought: str = "",
         convo: Conversation | None = None, refused: list[dict] | None = None) -> Decision | None:
    """问下一步。不合规矩就把原因告诉模型再问；还不行返回 None：没有结论就是不动手。
    why：传一个列表进来，每次被拦下的原因都记在里面，好告诉用户卡在哪。
    连着退回 retries 次后再给最后一次机会：只许换做法、问用户或照实说做不成（规矩一条不放松）。
    plain：不走工具调用，直接写 JSON（工具调用的格式刚才在原地打转）；会换掉提示开头的工具说明，本地模型要整段重读，只在打转时用。
    brisk：刚才想了很久没想完，这次先不想、直接写；给出的是查、看、回答这类做错了也能重来的就用它，
    要动手的（点、发、改）不算数，再想清楚问一次。
    thought：刚才想到一半的那些，接着用，不从头想。
    refused：传一个列表进来，每次被拦下的回答（工具和参数）都记在里面，好查原因。
    convo：这件事的消息历史（只往后追加，本地模型服务的缓存才用得上）；不给就每次整条拼（评测用）。"""
    messages = convo.prompt(s) if convo is not None else [Message("system", system_prompt(s)), Message("user", describe(s))]

    def add(*more: Message) -> list[Message]:
        if convo is not None:
            for m in more:
                convo.add(m)
            return list(convo.messages)
        return [*messages, *more]

    if hurry:  # 刚才想太久没想完：温度 0 原样再问还是一样久
        messages = add(Message("user", "这一步不要想太久：看当前画面，直接决定。"
                               + (THOUGHT_SO_FAR.format(thought) if thought else "")))

    def ask(messages: list[Message], temperature: float, think: bool, room: dict[str, Any]) -> dict | None:
        if plain:
            return ask_json(llm, messages, temperature=0.3, think=think, tell_errors=True, **room)
        try:
            return _ask(llm, messages, s, temperature=temperature, think=think, **room)
        except LLMTooLong as e:
            if not e.written:
                raise
            # 回答写到一半卡住：带上写好的接着写，换个温度，不再想一遍；又卡住就照常抛出
            return _ask(llm, add(Message("user", LOOPED.format(e.written))), s, temperature=0.6, think=False,
                        max_seconds=BRISK_SECONDS)

    ready = not hurry and answer_ready(s)
    brisk = brisk or ready
    unreadable = False
    misshapen = 0  # 参数格式写坏了几次
    kinds: set[str] = set()  # 已经被哪几种原因退回过
    stuck = False  # 又撞上退回过的同一种原因：温度 0 再问还是一样的回答
    unread = 0  # 因为没读到底被退回几次
    last = retries + 1 if retries else 0
    for attempt in range(last + 1):
        # 全程思考：关了会错，开关来回切一次还要多等约 6 秒
        # 错了能重来的（游戏、小工具）不写思考过程，快得多；错不起的地方照常想
        # 回合制的（数独、棋）例外：不想就下会顾不上对方的威胁、来回撤步
        # 错了能重来的（游戏）已经想超时一次、被掐断的这一步：不再想，凭当前画面先走一步（用户同意的，2026-11-07）；
        # 下一步照常想。错不起的地方（发消息、付钱这类）照样要想清楚
        think = thinks_first(s) and not (hurry and s.tolerant) and not brisk
        room: dict[str, Any] = {"max_seconds": BRISK_SECONDS} if brisk else {}
        raw = ask(messages, 0.3 if misshapen or stuck or hurry else 0, think, room)
        if raw is None:  # 回的东西读不懂（没调工具、JSON 写坏了）：提醒一句格式再问一次，还不行才放弃
            if unreadable:
                return None
            unreadable = True
            messages = add(Message("user", UNREADABLE))
            raw = ask(messages, 0.3 if hurry else 0, think, room)
            if raw is None:
                return None
        raw = _shaped(raw)
        try:
            decided = check(raw, s)
        except Rejected as e:
            unread += isinstance(e, NotReadThrough)
            misshapen += isinstance(e, BadShape)
            stuck = _reason_kind(e) in kinds
            kinds.add(_reason_kind(e))
            if ready:  # 不想就写的没通过：接下来照常想
                brisk = ready = False
            told = str(e)
            if retries and attempt == last - 1:
                told = f"{told}。{LAST_CHANCE.format(n=attempt + 1)}"
            elif isinstance(e, BadShape) and misshapen > 1:
                told = f"{told}。{ONE_STEP}"
            elif stuck and not isinstance(e, NotReadThrough):
                told = f"{told}。{REPEATED}"
            args = raw.get("args")
            written = str(args.get("result") or "") if isinstance(args, dict) and raw.get("tool") == "finish" else ""
            if len(written) >= draft_edits.KEEP_FROM:  # 写好的长回答留着：下一次只改几处，不整篇重写
                s = replace(s, draft=written)
                told = f"{told}。{draft_edits.ONLY_EDIT}"
            if isinstance(e, NoReply):
                s = replace(s, reply_optional=True)
            if unread > NOT_READ_TIMES and (partial := _as_far_as_read(raw, s)) is not None:
                if convo is not None:
                    convo.answered(raw)
                return partial
            if why is not None:
                why.append(str(e))
            if refused is not None:
                refused.append({"tool": raw.get("tool"), "args": raw.get("args")})
            if convo is not None:
                convo.refused(raw, told)
                messages = list(convo.messages)
            if attempt == last:
                return None
            if convo is None:
                said = json.dumps({"tool": raw.get("tool"), "args": raw.get("args")}, ensure_ascii=False)[:600]
                messages = [*messages, Message("assistant", said), Message("user", f"这个回答不能执行：{told}。重新决定。")]
            continue
        if brisk and not traits.of(decided.tool).resumable:
            brisk = False
            continue
        if convo is not None:
            convo.answered(raw)
        return decided
    return None
