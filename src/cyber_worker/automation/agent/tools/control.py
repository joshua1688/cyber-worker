"""控制类工具：交差、做不了、问用户、交给审核。"""

from __future__ import annotations

import re
import time
import traceback
from contextlib import suppress
from datetime import date
from functools import partial

from cyber_worker.automation.agent import keep_steps, other_ways, ranked_rows, whole_list
from cyber_worker.automation.agent.base import LiveCancelled, LiveError
from cyber_worker.automation.agent.draft import Draft
from cyber_worker.automation.agent.guards import conflicts
from cyber_worker.automation.agent.guards.finish import (
    REST_IS_FINE,
    add_long_shot_gap,
    add_mixed_note,
    add_read_gap,
    add_sum_note,
    before_finish,
    drop_pointers,
    place_note,
    unread_numbers,
)
from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.agent.shown_cards import shown_cards
from cyber_worker.automation.agent.tools import ask_form, attach, post, publish
from cyber_worker.automation.agent.tools.qr_login import NO_PAGE, NOT_FOUND, QrLogin
from cyber_worker.automation.agent.tools.workflows import just_moves
from cyber_worker.engine import choice, cite, days_off, page_sources, planner, touch_up
from cyber_worker.engine.markup import close_bold
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.shown import mask_phones
from cyber_worker.engine.today import DAY_TALK
from cyber_worker.engine.voice.occasions import WRITTEN
from cyber_worker.engine.weekday import add_mismatch_note, put_weekdays_right, wrong_dates, wrong_days

NO_ANSWER_NOTE = "等了一阵没等到你回答，这件事先停在这儿；想接着做再跟我说"


# 退回以后模型常只解释退回的那一点，正文就丢了
FULL_AGAIN = ("\n（用户还没看到这份，原稿程序留着。只要改几处就在 finish 里只写 edits：[{old: 抄原稿里要换的字, new: 换成什么}]，"
              "不写 result，没提到的地方原样保留；核对过原稿没错就写 edits: []；要重查、大半都要改才重新写完整的 result。"
              "不要解释为什么退回、哪里改了）")
CARDS_KEPT = "（已经给出的卡片还在，用户看得到，不用重发，只改 finish 里的回答）"


MAX_QUESTIONS = 3  # 一件事最多问用户几次


def worked_out(done: list[str]) -> str:
    """这件事里用计算工具算出来的数，连同约到整数、一位小数的写法。"""
    nums = [float(x) for line in done if line.startswith(("算：", "算好了")) for x in re.findall(r"= (-?\d+(?:\.\d+)?)", line)]
    return " ".join(f"{x:g} {round(x)} {round(x, 1):g} {round(x, 2):g}" if abs(x) < 1e5 else f"{x:.2f} {round(x)}" for x in nums)


def touched_up(rt, c: Turn, marked: str) -> str:
    """数字、排名、出处对不上的句子当场改对，改不了的注明；用时和改了几处记进运行记录。"""
    began = time.monotonic()
    run, st = c.run, c.task
    said = " ".join([run.text, *(x.get("you", "") for x in getattr(run, "talk", ())), *st.steers])
    unread = unread_numbers(rt, c, cite.strip(marked))
    said = f"{said} {worked_out(st.done)}"  # 用计算工具算出来的数是有根据的，来源里当然没有
    said += " ".join(line.partition(days_off.MARK)[2] for line in st.done if days_off.MARK in line)  # 程序照通知算的日子也是
    got = (rt.touch_up or partial(touch_up.repair, None))(marked, run.sources, said, unread, run.facts)
    run.checks = {**run.checks, "sec": round(time.monotonic() - began, 1), "fixed": got.fixed, "noted": got.noted}
    return got.answer


UNCHECKED = "这份回答没能核对完，要紧的数字用之前再看一眼。"


def _checked(rt, c: Turn, marked: str, answer: str) -> tuple[str, bool]:
    """交差前核对：（要退回的话，核对完了没有）。核对的程序自己出错时不退回也不算这件事失败：写好的回答照样交，写明没核对完。"""
    try:
        return before_finish(rt, c, marked, answer) or "", True
    except (LiveError, LiveCancelled):
        raise
    except Exception:  # noqa: BLE001 —— 核对规则很多，哪条出错都不能丢掉用户等了半天的回答
        traceback.print_exc()
        return "", False


@tool("finish")
def _do_finish(rt, c: Turn) -> None:
    """交差：先等在下的文件、过一遍交差前核对；新建的工作流做成了顺手存下。"""
    run, a, st = c.run, c.args, c.task
    # 还有在下的：等下完再交差，结果有变就让它照新的说
    if run.files is not None and st.first("files") and (changed := rt._await_files(run)):
        st.done.append(changed)
        return
    files = [str(x) for x in a.get("files") or []]  # 要发给用户的本机文件
    if files and (bad := attach.problems(files)):
        st.done.append(bad)
        return
    result = whole_list.whole_answer(str(a.get("result", "")), st)
    check = wrong_days if DAY_TALK.search(run.text) else wrong_dates  # 没在排日子的：单单星期写错，下面直接改对
    if (wrong := check(result, "\n".join([*st.done, *st.viewed]))) and st.first("weekday"):
        st.done.append(f"{'；'.join(wrong)}。日子是照错的星期推的：对着日历重新排一遍再答，别只改这几个字（用户还没看到这份）")
        run.sent_back = str(a.get("result", ""))
        return
    marked = cite.put_year_right(result, run.sources, date.today())  # 带出处编号的原样：核对出处、配引用原文用
    marked = cite.name_sources(put_weekdays_right(marked, "\n".join([*st.done, *st.viewed])), run.sources)
    if run.sources.items:  # 在浏览器里读到的那几句，模型没有编号可标：程序对上
        shown = "\n".join([*(t for _, t in c.seen), *st.viewed])
        opened = page_sources.pages(st.done, planner.DATA_OPEN)
        marked = page_sources.mark(marked, opened, shown, run.sources)
        # 算出来的、用户文件里的数不用网上的出处
        own = [x for x in [*st.done, *st.viewed] if not x.startswith((planner.SEARCHED, planner.FETCHED))]
        marked = page_sources.mark_searched(marked, run.sources, page_sources.own_facts("\n".join([run.text, *st.steers]), own))
    answer = mask_phones(cite.strip(marked), " ".join([run.text, *st.steers]))
    st.unsettled = ()
    note, checked_all = _checked(rt, c, marked, answer)
    if note:
        run.draft = Draft(marked, st.unsettled) if st.unsettled else None
        st.returned = max(st.returned, answer, key=len)
        if getattr(run, "asks", None):
            run.asks[-1]["returned"] = note[:200]  # 为什么退回，写进运行记录
        run.sent_back = str(a.get("result", ""))  # 模型自己写的原样：它照这份抄要改的字
        st.done.append(note + FULL_AGAIN + (CARDS_KEPT if run.cards else ""))
        return
    if c.d.refine is not None and marked.strip():
        began = time.monotonic()
        marked = put_weekdays_right(c.d.refine(marked), "\n".join([*st.done, *st.viewed]))
        answer = mask_phones(cite.strip(marked), " ".join([run.text, *st.steers]))
        run.checks = {**run.checks, "polish": round(time.monotonic() - began, 1)}
    if run.sources.items:
        marked = touched_up(rt, c, marked)
        answer = mask_phones(cite.strip(marked), " ".join([run.text, *st.steers]))
    if run.sources.items and rt.attribution is not None:  # 查过网的：说法和标的来源逐条对一遍，对不上的当场改掉，不用整份重写
        checked = rt.attribution(marked, run.sources, " ".join([run.text, *st.steers]))
        if checked != marked:
            marked, answer = checked, mask_phones(cite.strip(checked), " ".join([run.text, *st.steers]))
    if run.sources.items and getattr(rt, "opinions", None):  # 转述的好评差评：没标编号的上面查不到，这里对着原文逐行核对
        with suppress(LLMError, LLMUnavailable, LLMTooLong):
            marked = rt.opinions(marked, run.sources, [*(t for _, t in c.seen), *st.viewed])
            answer = mask_phones(cite.strip(marked), " ".join([run.text, *st.steers]))
    if a.get("attach") == "found" and run.found:  # 找到的原文由程序附上：不让模型一个字一个字抄（又慢又可能抄错）
        answer = f"{answer.rstrip()}\n\n" + "\n".join(run.found)
    if not checked_all:
        answer = f"{answer.rstrip()}\n\n{UNCHECKED}"
    goal = "；".join([run.text, *st.steers])  # 用户中途改了主意，按改过的算
    rec = st.rec
    building_done = st.building and rec.steps and not rec.mixed and not rec.unreplayable and not just_moves(rec.steps)
    judged = {}
    if st.saved_workflow and rt._judge:  # 它自己说要存的：没办成就撤掉（只从办成的里学）
        judged = {"outcome": rt._judge(goal, answer + shown_cards(run.cards))}  # 判过了：给修为时不用再判
        if judged["outcome"] not in keep_steps.DONE:
            rt._library.discard(st.saved_workflow)
            st.saved_workflow = ""
    elif building_done:
        keep_steps.after_task(rt, run, st, goal, answer + shown_cards(run.cards))
    if files:
        attach.attach(rt, run, files)
    if run.cards:
        answer = drop_pointers(answer)
    answer = add_sum_note(answer)
    answer = add_mismatch_note(answer, "\n".join([run.text, *st.steers, *(x for x in st.done if x.startswith("读了「"))]))
    answer = conflicts.add_note(rt, run, st, answer, marked)
    answer = add_long_shot_gap(answer, st.done)
    answer = add_mixed_note(run, c, answer)
    answer = whole_list.drop_correction(answer, run.text, st)
    answer = ranked_rows.add_ties(run, answer, [*st.viewed, *(t for _, t in c.seen)])
    if way := other_ways.told("；".join([run.text, *st.steers]), answer, st.done):
        answer = f"{answer.rstrip()}\n\n{way}"
    if REST_IS_FINE not in st.once:
        answer = add_read_gap(answer, st.done, place_note(st.driver))
    answer = close_bold(answer)
    with rt._lock:
        run.cites = cite.cites(marked, run.sources)
    c.end({"result": answer, "note": answer or "做完了。", "workflow_id": st.saved_workflow or st.used_workflow, **judged})


@tool("fail")
def _do_fail(rt, c: Turn) -> None:
    if back := c.task.ignored_pick(c.task.worked(c.run)):
        c.task.done.append(back)
        return
    raise LiveError(str(c.args.get("reason", "做不了")))


@tool("ask_user")
def _do_ask_user(rt, c: Turn) -> None:
    """问用户：等回答（选项 / 几道题一起问），回答当成用户补充的话；同一个问题不追着问。"""
    run, a, st = c.run, c.args, c.task
    question = str(a.get("question", "")) or "需要你说清楚一点。"
    if rt._unread(run):
        st.done.append(f"正要问「{question}」，用户先说了话，还没问：先照他说的办，还需要问再问")
        return
    options = list(a.get("options") or [])
    questions = list(a.get("questions") or [])
    if publish.wanted(options):
        publish.settle(rt, c)
        return
    if not options and not questions:  # 选项写在一句话里（「1）……2）……」）：拆开，页面一项一行
        question, options = choice.options_in(question)
    if question in st.asked or len(st.asked) >= MAX_QUESTIONS:  # 问过了还问：不再追着问，这件事到这里
        c.end({"note": f"这件事先放下了，还差：{question}"})
        return
    scan = None
    login = any(o.get("takeover") or o.get("secrets") for o in options)
    if (a.get("qr") or login) and c.driver is None and "登录" in question and st.first("login_page"):
        c.done.append(NO_PAGE)
        return
    if (a.get("qr") or login) and c.driver is not None:
        # 问登录时程序自己在屏幕上找码（模型常常没写 qr）：有码就截下来放在问题下面给你扫，等的时候盯着登录页
        scan = QrLogin(rt, run, c.driver)
        if scan.start():
            # 扫码就是推荐的办法：下面的是扫不了时的备选，先填账号密码、再我来操作、再别的
            options = sorted(({k: v for k, v in o.items() if k != "recommend"} for o in options),
                             key=lambda o: 0 if o.get("secrets") else 1 if o.get("takeover") else 2)
        else:
            closed, scan = scan.gone, None
            if closed and "登录" in question and st.first("login_page"):
                c.done.append(NO_PAGE)
                return
            if not login:  # 说了有码、屏幕上却找不到：告诉模型，不问
                c.done.append(NOT_FOUND)
                return
    st.asked.append(question)
    fields = list(a.get("fields") or [])
    reply = (ask_form.ask(rt, run, question, options, fields) if fields
             else rt._wait_answer(run, question, options, questions, qr=scan))
    if reply is None:  # 等太久没等到：问题已经在聊天里了，收尾不再照抄一遍
        c.end({"note": NO_ANSWER_NOTE})
        return
    if fields:
        st.steers.append(reply)
        st.done.append(f"问了用户「{question}」，用户回答：{reply}")
        return
    if questions:
        reply = rt._picked_many(run, question, questions, reply,
                                choice.situation_of(run.text) or str(a.get("about") or ""))
    elif options:  # 程序认得出的情况（只发来链接 / 文件）用程序的固定名字记，模型每次的说法都不一样
        reply = rt._picked(run, question, options, reply,
                           choice.situation_of(run.text) or str(a.get("about") or ""))
    picked = choice.pick(reply, options) if options else None
    off = post.declined(options, picked, reply)
    if off and picked is not None:  # 一条都不发（只点了几个平台的，点了的照发）
        st.put_off_said = reply
    for item_id in off if rt.put_off else ():
        rt.put_off(item_id)
    st.steers.append(reply)
    st.done.append(f"问了用户「{question}」，用户回答：{reply}")
    first = str(options[0].get("title", "")) if options and isinstance(options[0], dict) else ""
    st.pick = (first, st.worked(run)) if first and reply.strip() == first.strip() else None


@tool("to_review")
def _do_to_review(rt, c: Turn) -> None:
    """模型自己写的话不直接发：放进审核，用户点了才发。"""
    a, done = c.args, c.task.done
    if c.run.review_item:  # 就是从审核里拿出来发的：再写一条会重复，文案也不是用户定的那一版了
        done.append(f"to_review 没成：要发的就是审核里的第 {c.run.review_item} 条，内容用户已经定好了，不用再写。"
                    "照这件事里写的标题、正文、配图，一字不改去发")
        return
    if a.get("occasion") in WRITTEN and rt._review:  # 评论、发帖、朋友圈：写作模块写成稿，预览 + 问现在发还是定时
        post.handle(rt, c)
        return
    to, text = str(a.get("to", "")), str(a.get("text", ""))
    if not rt._review:
        c.end({"note": f"拟好了，发给 {to}：{text}（这里没有审核，这次不会发）"})
        return
    opened = [x[3:] for x in done if x.startswith("打开 ") and "失败" not in x]
    item_id = rt._review(app=opened[-1] if opened else "", to=to, draft=text,
                         said=str(a.get("said", "")), why=str(a.get("why", "")), workflow=str(a.get("workflow", "")))
    c.end({"note": f"拟好了，放进了审核（第 {item_id} 条）：发给 {to}「{text}」。你在审核页点了才会发"})
